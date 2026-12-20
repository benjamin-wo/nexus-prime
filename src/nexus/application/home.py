"""The front desk's "needs you" list: what each department is waiting on the user
for, most pressing first. Building the list changes nothing; each item links to the page
that settles it, and some carry buttons (``FeedAction``) that settle it in place by calling
an endpoint that already exists.

Order (``needs_you``): urgent items, then items about today, then the rest; within each
group by department (accounting, investment, travel), and as found within a department.
Each item's ``when`` says which group it is in.
"""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from nexus.application import bills as bill_cases
from nexus.application import bookings as booking_cases
from nexus.application import budgets as budget_cases
from nexus.application import day_radar, radar
from nexus.application import duplicates as duplicate_cases
from nexus.application import email as email_cases
from nexus.application import trips as trip_cases
from nexus.application.fx import RateSource
from nexus.application.ports import UnitOfWork
from nexus.domain.alerts import AlertKind, MarketAlert, moved_in
from nexus.domain.bookings import Booking, BookingKind
from nexus.domain.email import EmailStatus, ExpenseDraft, InboundEmail, read_amount
from nexus.domain.ledger import Source, Transaction, User
from nexus.domain.market import REGULAR_OPEN, US_MARKET, is_trading_day, previous_trading_day
from nexus.domain.plans import SavedPlan
from nexus.domain.trips import Trip, TripStatus

type UowFactory = Callable[[], UnitOfWork]

# Bills due within this many days are worth a mention.
BILL_DAYS = 7
# Budgets this far used are worth a mention.
BUDGET_PERCENT = 80
DUPLICATE_DAYS = 30
# A trip starting within this many days with things left to do is worth a mention.
PREP_DAYS = 7

# How soon an item needs the user (``FeedItem.when``), most pressing first.
WHEN_ORDER = {"now": 0, "today": 1, "soon": 2}
DEPARTMENT_ORDER = {"accounting": 0, "investment": 1, "travel": 2}


@dataclass(frozen=True, slots=True)
class FeedAction:
    """A button on an item: one request to the web API that settles (part of) it."""

    key: str  # stable, e.g. "went_through"
    label: str
    method: str  # "POST"
    path: str  # relative to /api, query string included
    body: dict[str, object] | None = None  # the JSON body to send, when the endpoint takes one


@dataclass(frozen=True, slots=True)
class FeedItem:
    department: str
    # "email", "duplicates", "budget", "bill", "missed_move", "plan_hit", "big_move",
    # "earnings", "trip_budget", "booking", "booking_soon", "prep", "settle_up", "rate_watch"
    kind: str
    text: str
    link: str  # the web app page that deals with it
    urgent: bool = False
    actions: tuple[FeedAction, ...] = ()  # buttons that settle it without leaving the page
    today: bool = False  # it is about something today (not already urgent)
    # What the item is about, as data, so the web app can lay it out (a "when" column, a meter)
    # without reading the sentence: the bill's or budget's own name, how many days until a bill
    # is due (negative once overdue) and how much of a budget is used.
    subject: str | None = None
    days_until: int | None = None
    percent: int | None = None

    @property
    def when(self) -> str:
        """ "now" if urgent, else "today" if it is about today, else "soon"."""
        return "now" if self.urgent else "today" if self.today else "soon"


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


# The sections of the list are read at the same time, this many at once: each one opens its
# own unit of work (a connection of its own), and the pool is shared with everything else.
SECTIONS_AT_ONCE = 4


async def needs_you(
    uow: UowFactory, rates: RateSource, user: User, *, now: datetime
) -> list[FeedItem]:
    # Everything the list is made from is read first, at the same time (each read is
    # read-only and uses a unit of work of its own); the items are then put together in the
    # order they always were.
    gate = asyncio.Semaphore(SECTIONS_AT_ONCE)

    async def read[T](work: Awaitable[T]) -> T:
        async with gate:
            return await work

    (
        (emails, pairs, statuses, missed, bills),
        (trip, loose, to_settle, invest, travel),
    ) = await asyncio.gather(
        asyncio.gather(
            read(email_cases.overview(uow(), user.id, now=now)),
            read(
                duplicate_cases.find_pairs(
                    uow, user, now - timedelta(days=DUPLICATE_DAYS), now + timedelta(days=1)
                )
            ),
            read(budget_cases.budget_statuses(uow, rates, user, now=now)),
            read(bill_cases.missed_moves(uow, user, now=now)),
            read(bill_cases.list_bills(uow, user, now=now)),
        ),
        asyncio.gather(
            read(trip_cases.next_trip(uow, rates, user, now=now)),
            read(booking_cases.unattached(uow(), user.id)),
            read(trip_cases.to_settle(uow, rates, user, now=now)),
            read(_investment_items(uow, user, now)),
            read(_travel_items(uow, user, now)),
        ),
    )
    items: list[FeedItem] = []
    waiting = [e for e in emails.emails if e.status is EmailStatus.PENDING]
    if waiting:
        items.append(_email_item(waiting, user))
    if pairs:
        items.append(_duplicates_item(pairs, user))
    for status in statuses:
        if status.percent >= BUDGET_PERCENT:
            over = status.percent >= 100
            items.append(
                FeedItem(
                    "accounting",
                    "budget",
                    f"{status.name} budget {'is over' if over else 'is at'} {status.percent}%"
                    f" ({status.spent} of {status.limit})",
                    "/accounting/budgets",
                    urgent=over,
                    subject=status.name,
                    percent=status.percent,
                )
            )
    asked: set[tuple[UUID, date]] = set()
    for move in missed:
        asked.add((move.bill.id, move.due))
        query = f"?due={move.due.isoformat()}"
        items.append(
            FeedItem(
                "accounting",
                "missed_move",
                move.text(),
                "/accounting/budgets",
                urgent=False,
                actions=(
                    FeedAction(
                        "went_through",
                        "It went through",
                        "POST",
                        f"/bills/{move.bill.id}/paid{query}",
                    ),
                    FeedAction(
                        "skip", "Skip this month", "POST", f"/bills/{move.bill.id}/skip{query}"
                    ),
                ),
            )
        )
    for view in bills:
        if (view.bill.id, view.due) in asked:
            continue  # already asked about, with buttons
        if view.days_until <= BILL_DAYS and not view.snoozed(now):
            days = view.days_until
            when = (
                "overdue"
                if days < 0
                else "due today"
                if days == 0
                else "due tomorrow"
                if days == 1
                else f"due in {days} days"
            )
            amount = f" ({view.bill.amount})" if view.bill.amount else ""
            items.append(
                FeedItem(
                    "accounting",
                    "bill",
                    f"{view.bill.name}{amount} {when}",
                    "/accounting/budgets",
                    urgent=days <= 0,
                    actions=_bill_actions(view),
                    subject=view.bill.name,
                    days_until=days,
                )
            )
    percent = trip.spending.percent if trip else None
    if trip and trip.status is TripStatus.ONGOING and percent is not None:
        s = trip.spending
        if percent >= BUDGET_PERCENT:
            over = percent >= 100
            items.append(
                FeedItem(
                    "travel",
                    "trip_budget",
                    f"{trip.trip.destination} budget {'is over' if over else 'is at'} "
                    f"{percent}% ({s.spent} of {trip.trip.budget})",
                    f"/travel/trips/{trip.trip.id}",
                    urgent=over,
                    subject=trip.trip.destination,
                    percent=percent,
                )
            )
    today = now.astimezone(ZoneInfo(user.timezone)).date()
    loose = [b for b in loose if (b.draft.ends or b.starts) >= today]
    if loose:
        items.append(
            FeedItem(
                "travel",
                "booking",
                f"{_plural(len(loose), 'booking', 'bookings')} from email not on a trip",
                "/travel",
            )
        )
    for done, owed in to_settle:
        items.append(
            FeedItem(
                "travel",
                "settle_up",
                f"Settle up for {done.destination}: "
                f"{_plural(len(owed), 'person still owes', 'people still owe')} you",
                f"/travel/trips/{done.id}",
            )
        )
    items += invest
    items += travel
    # sorted() is stable: within a group, department by department, items stay as found.
    return sorted(items, key=lambda i: (WHEN_ORDER[i.when], DEPARTMENT_ORDER[i.department]))


# --- accounting: items that can be settled in place --------------------------------------


def _bill_actions(view: bill_cases.BillView) -> tuple[FeedAction, ...]:
    """Buttons for a bill that is due soon. "Mark paid" only where it completes without
    asking how much: a bill with a set amount, or one that is not spending and moves no
    money (it is only marked done). Otherwise the amount is asked for on the Budgets page,
    so only "Remind me later" is offered."""
    bill = view.bill
    snooze = FeedAction("snooze", "Remind me later", "POST", f"/bills/{bill.id}/snooze")
    if bill.amount is None and (bill.spending or bill.wallet_id is not None):
        return (snooze,)
    paid = FeedAction(
        "paid",
        f"Mark {bill_cases.done_word(bill)}",
        "POST",
        f"/bills/{bill.id}/paid?due={view.due.isoformat()}",
    )
    return (paid, snooze)


def _email_item(waiting: list[InboundEmail], user: User) -> FeedItem:
    """The receipts waiting in email. One that is clear (a spent amount, not flagged as the
    same payment as an entry already there, nor as a move between wallets) can be logged or
    skipped here; otherwise, or with several, the item only links to the Email page."""
    link = "/settings/email"
    plain = FeedItem(
        "accounting",
        "email",
        f"{_plural(len(waiting), 'receipt', 'receipts')} from email waiting for you",
        link,
    )
    if len(waiting) != 1:
        return plain
    [email] = waiting
    draft = ExpenseDraft.from_dict(email.draft or {})
    money = read_amount(draft.amount, draft.currency, user.home_currency)
    if (
        money is None
        or draft.received
        or email_cases.duplicate_of(email) is not None
        or email_cases.wallet_flag(email) is not None
    ):
        return plain
    what = f"{draft.merchant} receipt" if draft.merchant else "Receipt"
    return FeedItem(
        "accounting",
        "email",
        f"{what}, {money}, from your email",
        link,
        actions=(
            FeedAction("log", "Log it", "POST", f"/email/{email.id}/log", {}),
            FeedAction("skip", "Skip", "POST", f"/email/{email.id}/skip"),
        ),
    )


SOURCE_WORDS = {
    Source.TEXT: "typed in chat",
    Source.PHOTO: "from a photo",
    Source.EMAIL: "from email",
    Source.IMPORT: "from an import",
    Source.MANUAL: "added by hand",
}


def _duplicates_item(pairs: list[duplicate_cases.Pair], user: User) -> FeedItem:
    """The possible duplicates. A single pair of the same amount is described, and can be
    merged or kept as two payments here; with several, the item links to the ledger."""
    link = "/accounting/ledger"
    if len(pairs) != 1:
        return FeedItem(
            "accounting",
            "duplicates",
            f"{_plural(len(pairs), 'possible duplicate', 'possible duplicates')} to check",
            link,
        )
    first, second = pairs[0].first, pairs[0].second
    # Merging needs one amount and one direction; a pair found across currencies has neither.
    if first.direction is not second.direction or first.amount != second.amount:
        return FeedItem("accounting", "duplicates", "1 possible duplicate to check", link)
    tz = ZoneInfo(user.timezone)

    def when(t: Transaction) -> str:
        return f"{t.occurred_at.astimezone(tz):%-d %b} {SOURCE_WORDS[t.source]}"

    name = first.counterparty or second.counterparty or "A payment"
    other: dict[str, object] = {"other_id": str(second.id)}
    return FeedItem(
        "accounting",
        "duplicates",
        f"{name}, {first.amount}, may be logged twice: {when(first)} and {when(second)}",
        link,
        actions=(
            FeedAction("merge", "Same one", "POST", f"/transactions/{first.id}/merge", other),
            FeedAction(
                "keep_both", "Keep both", "POST", f"/transactions/{first.id}/not-duplicate", other
            ),
        ),
    )


# --- investment ------------------------------------------------------------------------


def _price(value: Decimal) -> str:
    return f"{value:,.2f}"


def _plan_level(plan: SavedPlan, kind: AlertKind) -> str | None:
    """The price a plan alert of this kind is about: the buy zone, the stop or the first
    target, as it reads in the text."""
    if kind is AlertKind.PLAN_STOP:
        return _price(plan.stop) if plan.stop is not None else None
    if kind is AlertKind.PLAN_TARGET:
        target = plan.first_target
        return _price(target) if target is not None else None
    if plan.entry_high is None:
        return None
    if plan.entry_low is not None and plan.entry_low != plan.entry_high:
        return f"{_price(plan.entry_low)} to {_price(plan.entry_high)}"
    return _price(plan.entry_high)


PLAN_WORDS = {
    AlertKind.PLAN_ENTRY: "its buy zone",
    AlertKind.PLAN_STOP: "its stop",
    AlertKind.PLAN_TARGET: "its first target",
}


def _plan_hit(alert: MarketAlert, plans: list[SavedPlan]) -> FeedItem:
    """A plan's price reached today. The alert row doesn't name its plan, so it is the
    user's one plan for the stock that was running that day and has the price in question;
    with none or several, the item links to the stock and leaves the price out."""
    found = [
        p
        for p in plans
        if p.symbol == alert.symbol
        and p.as_of <= alert.day <= p.valid_until
        and _plan_level(p, alert.kind) is not None
    ]
    plan = found[0] if len(found) == 1 else None
    level = _plan_level(plan, alert.kind) if plan else None
    text = f"{alert.symbol} reached {PLAN_WORDS[alert.kind]}" + (f" ({level})" if level else "")
    link = f"/investment/plans/{plan.id}" if plan else f"/investment/stocks/{alert.symbol}"
    return FeedItem("investment", "plan_hit", text, link, urgent=alert.urgent, today=True)


def _latest_session(now: datetime) -> date:
    """The trading day the latest big move belongs to: today once the session has opened,
    else (before it opens, on a weekend or on a listed holiday) the trading day before."""
    local = now.astimezone(US_MARKET)
    if is_trading_day(local.date()) and local.time() >= REGULAR_OPEN:
        return local.date()
    return previous_trading_day(local.date())


def _big_move(alert: MarketAlert, today: date) -> FeedItem:
    """A big move, said of "today" when the alert is of today's session, else of its
    weekday ("on Friday"): the move is the last session's and today's hasn't started."""
    when = "today" if alert.day == today else f"on {alert.day:%A}"
    change = moved_in(alert.text)
    text = f"{alert.symbol} {change} {when}" if change else f"{alert.symbol} moved a lot {when}"
    return FeedItem(
        "investment",
        "big_move",
        text,
        f"/investment/stocks/{alert.symbol}",
        today=alert.day == today,
    )


async def _investment_items(uow: UowFactory, user: User, now: datetime) -> list[FeedItem]:
    """Plan prices reached, big moves and earnings. "Today" is the New York trading day,
    which is how ``market_alerts`` keys an alert; earnings dates are New York dates too.
    Big moves are only raised during a session, so until today's opens (and all weekend or
    holiday) the latest session's are shown, worded by their weekday."""
    day = now.astimezone(US_MARKET).date()
    async with uow() as tx:
        alerts = await tx.investments.alerts_on(user.id, _latest_session(now))
        alerts = [a for a in alerts if a.kind is AlertKind.BIG_MOVE or a.day == day]
        plans = (
            await tx.investments.list_plans(user.id)
            if any(a.kind is not AlertKind.BIG_MOVE for a in alerts)
            else []
        )
        followed = {h.position.symbol for h in await tx.investments.list_holdings(user.id)}
        followed |= set(await tx.investments.list_watch(user.id))
        reporting = await tx.investments.upcoming_earnings(sorted(followed), day)
    items: list[FeedItem] = []
    for alert in alerts:
        if alert.kind is not AlertKind.BIG_MOVE:
            items.append(_plan_hit(alert, plans))
            continue
        items.append(_big_move(alert, day))
    for symbol, earnings in sorted(reporting.items()):
        if earnings.day <= day + timedelta(days=1):
            reports_today = earnings.day == day
            items.append(
                FeedItem(
                    "investment",
                    "earnings",
                    f"{symbol} reports earnings {'today' if reports_today else 'tomorrow'}",
                    f"/investment/stocks/{symbol}",
                    today=reports_today,
                )
            )
    return items


# --- travel ----------------------------------------------------------------------------

KIND_WORDS = {BookingKind.FLIGHT: "Flight", BookingKind.RAIL: "Train"}


def _soon_bookings(
    bookings: list[Booking], trip_ids: set[UUID], local: datetime
) -> list[tuple[datetime, FeedItem]]:
    """Departures and check-ins today or tomorrow on the user's trips, each with when it
    happens (to put them in order). Times are the booking's own local times, compared
    with the user's local ``local`` (no timezone), as for the reminders. A departure
    that has already left today is not listed."""
    today = local.date()
    tomorrow = today + timedelta(days=1)
    found: list[tuple[datetime, FeedItem]] = []
    for booking in bookings:
        d = booking.draft
        if booking.trip_id not in trip_ids:
            continue
        link = f"/travel/trips/{booking.trip_id}"
        check_in = d.check_in
        if d.kind is BookingKind.HOTEL and check_in is not None and check_in in (today, tomorrow):
            when = "today" if check_in == today else "tomorrow"
            where = d.hotel or d.provider or "your hotel"
            found.append(
                (
                    datetime.combine(check_in, time()),
                    FeedItem(
                        "travel",
                        "booking_soon",
                        f"Check in at {where} {when}",
                        link,
                        urgent=check_in == today,
                    ),
                )
            )
        elif d.kind in KIND_WORDS:
            for segment in d.segments:
                departs = segment.departs
                if departs is None or departs.date() not in (today, tomorrow):
                    continue
                if departs.date() == today and departs < local:
                    continue
                parts = [KIND_WORDS[d.kind], segment.number]
                if segment.destination:
                    parts.append(f"to {segment.destination}")
                when = "today" if departs.date() == today else "tomorrow"
                parts += [when, f"{departs:%H:%M}"]
                found.append(
                    (
                        departs,
                        FeedItem(
                            "travel",
                            "booking_soon",
                            " ".join(p for p in parts if p),
                            link,
                            urgent=departs.date() == today,
                        ),
                    )
                )
    return sorted(found, key=lambda pair: pair[0])


def _prep(trips: list[Trip], today: date) -> list[FeedItem]:
    """Trips starting within a week with things still to do on their Prep tab."""
    items: list[FeedItem] = []
    for trip in sorted(trips, key=lambda t: t.start):
        left = sum(1 for todo in trip.todos if not todo.done)
        if left and 0 <= (trip.start - today).days <= PREP_DAYS:
            items.append(
                FeedItem(
                    "travel",
                    "prep",
                    f"{_plural(left, 'thing', 'things')} to sort before {trip.destination}",
                    f"/travel/trips/{trip.id}?tab=prep",
                )
            )
    return items


async def _travel_items(uow: UowFactory, user: User, now: datetime) -> list[FeedItem]:
    """Bookings about to happen and trips about to start, on the user's own trips: shared
    trips are left out here as they are from ``next_trip`` and ``list_trips``."""
    local = now.astimezone(ZoneInfo(user.timezone)).replace(tzinfo=None)
    async with uow() as tx:
        trips = await tx.trips.list_trips(user.id)
        bookings = await tx.trips.upcoming_bookings(user.id, local.date())
    soon = _soon_bookings(bookings, {t.id for t in trips}, local)
    items = [item for _, item in soon] + _prep(trips, local.date())
    checks = await day_radar.inspections(uow, trips, bookings, now, user.timezone)
    decisions = [
        (signal.priority, watch.day, trip.id, signal) for trip, watch, _, signal in checks if signal
    ]
    if decisions:
        _, day, trip_id, signal = min(decisions, key=lambda row: row[:3])
        items.append(
            FeedItem(
                "travel",
                signal.kind,
                f"{day:%d %b} · {signal.text}",
                f"/travel/trips/{trip_id}?tab=prep&watch=day&day={day}",
                today=True,
            )
        )
        return items
    # At most one gentle prompt, for the earliest matching trip. All watches remain
    # visible in their trips. Use public evidence only, never a network call on Home.
    watching = [
        (trip, watch)
        for trip in sorted(trips, key=lambda t: (t.start, t.id))
        if (watch := radar.active(trip, user, local.date())) is not None
    ]
    results = await radar.observations(uow, [w for _, w in watching], now)
    for (trip, target), result in zip(watching, results, strict=True):
        if result and result.met:
            items.append(
                FeedItem(
                    "travel",
                    "rate_watch",
                    f"{trip.destination}: {target.amount} ≈ {result.cost} before fees "
                    f"(limit {target.ceiling}, {result.published:%d %b} rate)",
                    f"/travel/trips/{trip.id}?tab=money&watch=rate",
                    today=True,
                    subject=trip.destination,
                )
            )
            break
    return items
