"""What each kind of job does."""

import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from nexus.agent.graph import thread_id
from nexus.agent.memory_writer import MemoryWriter
from nexus.agent.service import Button
from nexus.application import bills as bill_cases
from nexus.application import bookings as booking_cases
from nexus.application import budgets as budget_cases
from nexus.application import costs, day_radar, erasure, radar
from nexus.application import demo as demo_cases
from nexus.application import departments as department_cases
from nexus.application import destination_photos as photo_cases
from nexus.application import email as email_cases
from nexus.application import investments as investment_cases
from nexus.application import market as market_cases
from nexus.application import market_alerts as alert_cases
from nexus.application import market_summary as summary_cases
from nexus.application import messaging as message_cases
from nexus.application import notifications as notify_cases
from nexus.application import plan_refresh as refresh_cases
from nexus.application import plans as plan_cases
from nexus.application import quotes as quote_cases
from nexus.application import receipts as receipt_cases
from nexus.application import research as research_cases
from nexus.application import salary as salary_cases
from nexus.application import stop_places as stop_cases
from nexus.application import subscriptions as subscription_cases
from nexus.application import trip_access as trip_access_cases
from nexus.application import whereabouts as whereabouts_cases
from nexus.application.budgets import TELEGRAM_SEND, UowFactory
from nexus.application.email import EmailRuntime
from nexus.application.fx import RateSource
from nexus.application.market import PriceSource
from nexus.application.ports import ReceiptStore
from nexus.application.quotes import Quotes
from nexus.application.research import NewsSource
from nexus.application.weather import Weather
from nexus.channels.telegram.client import TelegramClient, TelegramError
from nexus.channels.telegram.webhook import UNDO_EXPIRE, kept_buttons
from nexus.domain.departments import Run
from nexus.domain.ledger import User, UserId
from nexus.jobs.runner import Defer, Handler, Schedule

log = logging.getLogger(__name__)

BUDGETS_SWEEP = "budgets.sweep"
BILLS_SWEEP = "bills.sweep"
PAYDAY_SWEEP = "salary.sweep"
RECEIPTS_PURGE = "receipts.purge"
EMAIL_SWEEP = email_cases.SWEEP_JOB
NOTIFY_SWEEP = "notify.sweep"
NOTIFY_DIGEST = message_cases.DIGEST_SWEEP
NOTIFY_PRUNE = message_cases.PRUNE_JOB
SUBSCRIPTIONS_SWEEP = "subscriptions.sweep"
DEMO_PURGE = "demo.purge"
MEMORY_UPDATE = "memory.update"  # in PRIVATE_KINDS: its payload is the user's words
SCHEDULES = (
    Schedule(day_radar.SWEEP, day_radar.INTERVAL),
    Schedule(radar.SWEEP, radar.INTERVAL),
    Schedule(BUDGETS_SWEEP, timedelta(minutes=10)),
    Schedule(BILLS_SWEEP, timedelta(minutes=30)),
    Schedule(PAYDAY_SWEEP, timedelta(minutes=30)),
    Schedule(RECEIPTS_PURGE, timedelta(hours=1)),
    Schedule(EMAIL_SWEEP, timedelta(minutes=15)),
    Schedule(NOTIFY_SWEEP, timedelta(minutes=5)),
    Schedule(NOTIFY_DIGEST, timedelta(minutes=10)),
    Schedule(NOTIFY_PRUNE, timedelta(days=1)),
    Schedule(SUBSCRIPTIONS_SWEEP, timedelta(hours=6)),
    Schedule(market_cases.REFRESH_JOB, timedelta(hours=1)),
    Schedule(market_cases.NEWS_JOB, timedelta(hours=1)),
    Schedule(quote_cases.REFRESH_JOB, timedelta(minutes=5)),
    Schedule(summary_cases.SWEEP_JOB, timedelta(minutes=10)),
    Schedule(plan_cases.FOLLOW_JOB, timedelta(hours=1)),
    Schedule(refresh_cases.REFRESH_JOB, timedelta(hours=1)),
    Schedule(booking_cases.REMIND_JOB, timedelta(hours=1)),
    Schedule(photo_cases.PHOTOS_JOB, timedelta(minutes=30)),
    Schedule(stop_cases.STOPS_JOB, timedelta(minutes=30)),
    Schedule(whereabouts_cases.FOLLOW_JOB, timedelta(hours=1)),
    Schedule(DEMO_PURGE, timedelta(hours=1)),
)


class TelegramProgress:
    """A run's progress as one Telegram message, edited in place, with Cancel while
    it runs. Progress goes even in quiet hours: the user just asked for the work."""

    def __init__(self, telegram: TelegramClient) -> None:
        self._telegram = telegram

    async def show(self, run: Run, user: User, text: str) -> tuple[int | None, int | None]:
        if plan_cases.is_automatic(run):  # a plan refreshing by itself says nothing
            return run.chat_id, run.message_id
        chat_id = run.chat_id or user.telegram_chat_id
        if chat_id is None:
            return None, None
        buttons = [] if run.finished else [[Button("Cancel", f"run:cancel:{run.id}")]]
        if run.message_id is None:
            return chat_id, await self._telegram.send_message(chat_id, text, buttons or None)
        try:
            await self._telegram.edit_text(chat_id, run.message_id, text, buttons)
        except TelegramError as exc:
            # Unchanged text, or a message the user deleted: nothing to retry.
            log.info("could not edit a run's progress: %s", exc)
        return chat_id, run.message_id


def build_handlers(
    uow: UowFactory,
    telegram: TelegramClient,
    rates: RateSource,
    clock: Callable[[], datetime],
    archive: ReceiptStore | None = None,
    email: EmailRuntime | None = None,
    memory: MemoryWriter | None = None,
    departments: department_cases.Departments | None = None,
    prices: PriceSource | None = None,
    news: NewsSource | None = None,
    photos: photo_cases.PhotoFinder | None = None,
    origin: str | None = None,
    quotes: Quotes | None = None,
    zones: whereabouts_cases.ZoneFinder | None = None,
) -> dict[str, Handler]:
    async def send(payload: dict[str, Any]) -> Defer | None:
        """Message a user on Telegram under their notification rules (see
        ``application.messaging``): at once, held for quiet hours or a digest, and recorded."""

        async def post(chat_id: int, text: str, rows: message_cases.Buttons) -> None:
            buttons = [[Button(b["label"], b["data"]) for b in row] for row in rows]
            await telegram.send_message(chat_id, text, buttons or None)

        later = await message_cases.deliver(uow, payload, post, now=clock())
        return Defer(later) if later is not None else None

    async def for_each_user(
        user_ids: list[UserId], what: str, check: Callable[[User], Awaitable[object]]
    ) -> None:
        for user_id in user_ids:
            try:
                async with uow() as tx:
                    user = await tx.ledger.get_user(user_id)
                if user is not None and not user.is_demo:  # a demo is never messaged
                    with costs.scope(user=user_id):
                        await check(user)
            except Exception:
                # One user's failure must not stop the others; the next sweep retries.
                log.exception("%s failed for a user", what)

    async def sweep_budgets(_: dict[str, Any]) -> None:
        async with uow() as tx:
            user_ids = await tx.planning.users_with_budgets()
        await for_each_user(
            user_ids,
            "budget check",
            lambda user: budget_cases.check_budgets(uow, rates, user, now=clock()),
        )

    async def sweep_bills(_: dict[str, Any]) -> None:
        async with uow() as tx:
            user_ids = await tx.planning.users_with_bills()
        await for_each_user(
            user_ids,
            "bill reminders",
            lambda user: bill_cases.send_reminders(uow, user, now=clock()),
        )

    async def sweep_paydays(_: dict[str, Any]) -> None:
        async with uow() as tx:
            user_ids = await tx.planning.users_with_salary_schedules()
        await for_each_user(
            user_ids,
            "payday check-in",
            lambda user: salary_cases.payday_checkin(uow, user, now=clock()),
        )

    async def purge_receipts(_: dict[str, Any]) -> None:
        if archive is not None:
            erased = await receipt_cases.purge(uow, archive, now=clock())
            if erased:
                log.info("purged %d receipts", erased)

    async def sweep_email(_: dict[str, Any]) -> None:
        if email is None:
            return
        async with uow() as tx:
            connections = await tx.email.connections_to_sweep()
        for connection in connections:
            try:
                async with uow() as tx:
                    user = await tx.ledger.get_user(connection.user_id)
                mailbox = email.mailbox_for(connection.provider)
                if user is not None and not user.is_demo and mailbox is not None:
                    with costs.scope(user=user.id):
                        await email_cases.sweep(
                            uow,
                            mailbox,
                            email.reader,
                            email.cipher,
                            archive,
                            user,
                            connection,
                            now=clock(),
                            review_url=email.review_url,
                            rates=rates,
                        )
            except Exception:
                # One mailbox's failure must not stop the others; the next sweep retries.
                log.exception("email sweep failed for a mailbox")

    async def sweep_notifications(_: dict[str, Any]) -> None:
        async with uow() as tx:
            user_ids = await tx.planning.users_to_notify()
        review_url = email.review_url if email is not None else None
        await for_each_user(
            user_ids,
            "transaction updates",
            lambda user: notify_cases.notify(uow, rates, user, now=clock(), review_url=review_url),
        )

    async def sweep_digests(_: dict[str, Any]) -> None:
        queued = await message_cases.send_digests(uow, now=clock())
        if queued:
            log.info("digests: queued %d", queued)

    async def prune_notifications(_: dict[str, Any]) -> None:
        gone = await message_cases.prune(uow, now=clock())
        if gone:
            log.info("notifications: forgot %d", gone)

    async def sweep_subscriptions(_: dict[str, Any]) -> None:
        async with uow() as tx:
            user_ids = await tx.planning.users_to_notify()
        await for_each_user(
            user_ids,
            "subscription check",
            lambda user: subscription_cases.check(uow, user, now=clock()),
        )

    async def purge_demos(_: dict[str, Any]) -> None:
        """Erase the demo accounts whose 24 hours are up, with everything of theirs."""

        async def erase(user: User) -> None:
            await erasure.delete_user_data(
                uow, user, chat_thread=thread_id(user.id), store=archive, email=None
            )

        erased = await demo_cases.purge_expired(uow, now=clock(), erase=erase)
        if erased:
            log.info("demo: erased %d expired accounts", erased)

    async def update_memory(payload: dict[str, Any]) -> Defer | None:
        """Let the memory writer read what the user just said."""
        if memory is None:
            return None
        async with uow() as tx:
            user = await tx.ledger.get_user(UserId(UUID(payload["user_id"])))
        if user is not None:
            await memory.remember(uow, user, [str(m) for m in payload["messages"]], clock())
            await memory.sort_unsorted(uow, user)
        return None

    async def expire_undo(payload: dict[str, Any]) -> None:
        """Take the Undo button off a reply, leaving any others on it."""
        try:
            await telegram.set_buttons(
                int(payload["chat_id"]), int(payload["message_id"]), kept_buttons(payload)
            )
        except TelegramError as exc:
            # Deleted, too old, or already without it: nothing to retry for a button.
            log.info("could not take Undo off a message: %s", exc)

    async def refresh_prices(_: dict[str, Any]) -> None:
        if prices is not None:
            fetched = await market_cases.refresh(uow, prices, now=clock())
            log.info("price refresh: fetched %d stocks", fetched)
            if fetched:  # new closes: see what the plans make of them now
                await follow_plans({})
                found = await investment_cases.collect_dividends(uow, now=clock())
                if found:
                    log.info("price refresh: recorded %d dividends", found)

    async def refresh_quotes(_: dict[str, Any]) -> None:
        if quotes is not None:
            now = clock()
            fetched = await quote_cases.refresh(uow, quotes, now=now)
            if fetched:
                log.info("quote refresh: fetched %d stocks", fetched)
                try:  # alerts never fail the refresh
                    alerts = await alert_cases.check(
                        uow, await quotes.status(now, max_age=quote_cases.RUN_STATUS_AGE), now=now
                    )
                except Exception:
                    log.exception("market alerts failed")
                else:
                    if alerts:
                        log.info("market alerts: made %d", alerts)

    async def sweep_market_summary(_: dict[str, Any]) -> None:
        queued = await summary_cases.sweep(uow, now=clock())
        if queued:
            log.info("market summary: queued %d", queued)

    async def market_summary_for(payload: dict[str, Any]) -> None:
        await summary_cases.send(uow, rates, payload, now=clock())

    async def trip_photos(_: dict[str, Any]) -> None:
        if photos is not None:
            done = await photo_cases.sweep(uow, photos, now=clock())
            if done:
                log.info("trip photos: looked for %d", done)

    async def trip_stop_places(_: dict[str, Any]) -> None:
        # Wikipedia, the same client as the photos', finds where the stops are.
        if photos is not None and isinstance(photos.source, photo_cases.StopLocator):
            done = await stop_cases.sweep(uow, photos.source, now=clock())
            if done:
                log.info("trip stops: looked up places for %d trips", done)

    async def refresh_news(_: dict[str, Any]) -> None:
        if news is not None:
            now = clock()
            # An hour per stock while the US session is on, else six: ask the same market
            # status as the quotes do (the usual hours stand in when it can't be fetched).
            status = (
                await quotes.status(now, max_age=quote_cases.RUN_STATUS_AGE)
                if quotes is not None
                else None
            )
            fetched = await research_cases.refresh_news(uow, news, now=now, status=status)
            log.info("news refresh: fetched %d stocks", fetched)

    async def follow_plans(_: dict[str, Any]) -> None:
        alerts = await plan_cases.follow_plans(uow, now=clock())
        if alerts:
            log.info("plans: queued %d alerts", alerts)

    async def refresh_plans(_: dict[str, Any]) -> None:
        started = await refresh_cases.refresh_plans(uow, registry, quotes, now=clock())
        if started:
            log.info("plans: started %d refreshes", started)

    async def forecast_radar(_: dict[str, Any]) -> None:
        await day_radar.sweep(uow, zones if isinstance(zones, Weather) else None, clock())

    async def sweep_radar(_: dict[str, Any]) -> None:
        await radar.sweep(uow(), clock())

    async def check_rate(payload: dict[str, Any]) -> None:
        await radar.refresh(uow, rates, payload["base"], payload["quote"], clock())

    async def travel_reminders(_: dict[str, Any]) -> None:
        sent = await booking_cases.remind_everyone(uow, now=clock())
        if sent:
            log.info("travel: queued %d reminders", sent)

    async def follow_zones(_: dict[str, Any]) -> None:
        """Move users with a trip on to where it is today, and home when it is over."""
        if zones is not None:
            moved = await whereabouts_cases.follow_trips(uow, zones, now=clock())
            if moved:
                log.info("time zones: moved %d users with their trips", moved)

    async def trip_digest(payload: dict[str, Any]) -> None:
        """Tell a trip's owner what other people changed in it."""
        await trip_access_cases.send_digest(
            uow,
            UserId(UUID(payload["user_id"])),
            UUID(payload["trip_id"]),
            now=clock(),
            origin=origin,
        )

    registry = departments or department_cases.default_registry()
    progress = TelegramProgress(telegram)

    async def department_step(payload: dict[str, Any]) -> None:
        """One step of a department's run; the step queues the next itself."""
        async with uow() as tx:
            user = await tx.ledger.get_user(UserId(UUID(payload["user_id"])))
        if user is not None:
            await department_cases.advance(
                uow,
                registry,
                progress,
                user,
                UUID(payload["run_id"]),
                now=clock(),
                tries=int(payload.get("tries", 0)),
            )

    return {
        market_cases.REFRESH_JOB: refresh_prices,
        market_cases.NEWS_JOB: refresh_news,
        quote_cases.REFRESH_JOB: refresh_quotes,
        summary_cases.SWEEP_JOB: sweep_market_summary,
        summary_cases.USER_JOB: market_summary_for,
        photo_cases.PHOTOS_JOB: trip_photos,
        stop_cases.STOPS_JOB: trip_stop_places,
        plan_cases.FOLLOW_JOB: follow_plans,
        refresh_cases.REFRESH_JOB: refresh_plans,
        day_radar.SWEEP: forecast_radar,
        radar.SWEEP: sweep_radar,
        radar.REFRESH: check_rate,
        booking_cases.REMIND_JOB: travel_reminders,
        whereabouts_cases.FOLLOW_JOB: follow_zones,
        trip_access_cases.DIGEST_JOB: trip_digest,
        department_cases.STEP_JOB: department_step,
        UNDO_EXPIRE: expire_undo,
        MEMORY_UPDATE: update_memory,
        SUBSCRIPTIONS_SWEEP: sweep_subscriptions,
        NOTIFY_SWEEP: sweep_notifications,
        NOTIFY_DIGEST: sweep_digests,
        NOTIFY_PRUNE: prune_notifications,
        EMAIL_SWEEP: sweep_email,
        RECEIPTS_PURGE: purge_receipts,
        TELEGRAM_SEND: send,
        BUDGETS_SWEEP: sweep_budgets,
        BILLS_SWEEP: sweep_bills,
        PAYDAY_SWEEP: sweep_paydays,
        DEMO_PURGE: purge_demos,
    }
