"""JSON API for the web cockpit. Thin: parse, call a use case, shape the result."""

import asyncio
import base64
import binascii
import re
from collections.abc import Callable
from collections.abc import Mapping as MappingType
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal, Self
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.datastructures import UploadFile

from nexus.agent.graph import thread_id
from nexus.agent.service import Reply
from nexus.application import access, erasure, fx, ops
from nexus.application import bills as bill_cases
from nexus.application import budgets as budget_cases
from nexus.application import cashflow as cashflow_cases
from nexus.application import categories as category_cases
from nexus.application import category_rules as rule_cases
from nexus.application import demo as demo_cases
from nexus.application import departments as department_cases
from nexus.application import duplicates as duplicate_cases
from nexus.application import home as home_cases
from nexus.application import memory as memory_cases
from nexus.application import messaging as message_cases
from nexus.application import month_outlook as outlook_cases
from nexus.application import notifications as notify_cases
from nexus.application import receipts as receipt_cases
from nexus.application import salary as salary_cases
from nexus.application import setup as setup_cases
from nexus.application import speaking as speaking_cases
from nexus.application import speech as speech_rules
from nexus.application import splits as split_cases
from nexus.application import statements as statement_cases
from nexus.application import subscriptions as subscription_cases
from nexus.application import transactions as tx_cases
from nexus.application import users as user_cases
from nexus.application import voice as voice_cases
from nexus.application import wallet_figures as figure_cases
from nexus.application import wallets as wallet_cases
from nexus.application import whereabouts as whereabouts_cases
from nexus.application.ports import LedgerQuery, SortField, SpeakError
from nexus.application.statements import Verdict
from nexus.application.users import RegisterUser
from nexus.channels.web.chat_stream import stream_refusal, stream_talk, stream_turn
from nexus.channels.web.csv_export import to_csv
from nexus.channels.web.security import (
    COOKIE,
    Auth,
    Authed,
    Runtime,
    TripAuth,
    WebRuntime,
    check_origin,
    clear_session_cookie,
    client_ip,
    demo_use,
    limit,
    set_session_cookie,
)
from nexus.channels.web.telegram_login import (
    LoginRejected,
    TelegramIdentity,
    verify_login,
    verify_webapp,
)
from nexus.domain import wallets as wallet_rules
from nexus.domain.demo import forbid as forbid_demo
from nexus.domain.departments import Run
from nexus.domain.errors import Forbidden, InvalidInput, NotFound
from nexus.domain.ledger import (
    Category,
    Direction,
    Lineage,
    Role,
    Source,
    Transaction,
    TransactionStatus,
    User,
    Wallet,
    ZoneSource,
)
from nexus.domain.money import Money
from nexus.domain.notifications import (
    Frequency,
    Level,
    NotificationSettings,
    Status,
    label,
)
from nexus.domain.planning import MAX_PAYER, Cadence, PayRule, next_month_start
from nexus.domain.statement_pdf import PAGE_BREAK
from nexus.domain.statements import AmountSign, DateOrder, Mapping, StatementImport
from nexus.domain.voice import PRESETS, VoiceSettings
from nexus.infra.pdf.pages import page_images
from nexus.infra.pdf.text import PasswordNeeded, pdf_text

router = APIRouter(prefix="/api")
# The one page-level route the bot's sign-in link needs, outside /api (the SPA owns /login).
login_link_router = APIRouter()
EXPORT_LIMIT = 10_000


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# --- shapes -----------------------------------------------------------------------


class MoneyOut(Model):
    amount: str
    currency: str


def money(value: Money) -> MoneyOut:
    return MoneyOut(amount=str(value.amount), currency=value.currency)


class HomeAmountOut(Model):
    """A foreign amount in the user's home currency; amount is None if no rate was available."""

    amount: MoneyOut | None
    rate: str | None  # one unit of the original currency in the home currency
    rate_date: date | None  # the day that rate was published


class ShareOut(Model):
    name: str
    share: MoneyOut
    repaid: MoneyOut


class SplitOut(Model):
    own_share: MoneyOut  # what the bill cost the user, if everyone pays back
    people: list[ShareOut]


class LinkOut(Model):
    """The transaction on the other side of a repayment: for a bill, the money in
    that paid part of it back; for money in, the bill it paid back."""

    transaction_id: UUID
    counterparty: str | None
    occurred_at: datetime
    name: str  # who paid back
    amount: MoneyOut


class TwinOut(Model):
    """Another transaction that looks like the same payment."""

    transaction_id: UUID
    counterparty: str | None
    occurred_at: datetime
    amount: MoneyOut


class WalletRefOut(Model):
    """A wallet as a transaction names it."""

    id: UUID
    name: str
    kind: str


def wallet_ref(wallets: MappingType[UUID, Wallet], wallet_id: UUID | None) -> WalletRefOut | None:
    wallet = wallets.get(wallet_id) if wallet_id else None
    return WalletRefOut(id=wallet.id, name=wallet.name, kind=wallet.kind.value) if wallet else None


class PaidWithOut(Model):
    """The wallet an expense was paid with."""

    id: UUID
    name: str
    kind: str
    last4: str | None  # a card's last four digits, if it has them


def paid_with_ref(wallets: MappingType[UUID, Wallet], wallet_id: UUID | None) -> PaidWithOut | None:
    wallet = wallets.get(wallet_id) if wallet_id else None
    if wallet is None:
        return None
    return PaidWithOut(id=wallet.id, name=wallet.name, kind=wallet.kind.value, last4=wallet.last4)


class TransactionOut(Model):
    id: UUID
    direction: str  # "in", "out", or "move" (between two of the user's wallets)
    amount: MoneyOut
    home: HomeAmountOut | None = None  # set on listings for foreign-currency rows
    occurred_at: datetime
    counterparty: str | None
    category_id: UUID | None
    category_rule_id: UUID | None = None  # the rule that chose the category, if one did
    notes: str | None
    status: str
    source: str
    deleted: bool
    has_receipt: bool = False  # set on listings
    split: SplitOut | None = None  # a bill shared with others
    links: list[LinkOut] = []  # repayments to or from other transactions
    own: MoneyOut | None = None  # the user's own money in it, when friends paid part back
    duplicate: TwinOut | None = None  # set on listings: a possible second record of it
    # A move only: where the money left and where it went. Both null for in and out.
    from_wallet: WalletRefOut | None = None
    to_wallet: WalletRefOut | None = None
    received: MoneyOut | None = None  # a move only: what arrived, when that isn't ``amount``
    # Money out only: the wallet (a card, the main account, Cash) it was paid with; null for none.
    paid_with: PaidWithOut | None = None


def home_out(conversion: fx.Conversion) -> HomeAmountOut:
    rate = conversion.rate
    return HomeAmountOut(
        amount=money(conversion.home) if conversion.home else None,
        rate=str(rate.value) if rate else None,
        rate_date=rate.effective if rate else None,
    )


def _moved(tx: Transaction, moved: Lineage | None) -> dict[str, Any]:
    if moved is None:
        return {}
    found: dict[str, Any] = {}
    if moved.shares:
        people = [
            ShareOut(
                name=s.participant_name,
                share=money(s.share),
                repaid=money(
                    sum(
                        (
                            link.amount
                            for link in moved.links
                            if link.bill_id == tx.id and link.participant_name == s.participant_name
                        ),
                        Money.zero(s.share.currency),
                    )
                ),
            )
            for s in moved.shares
        ]
        others = sum((s.share for s in moved.shares), Money.zero(tx.amount.currency))
        found["split"] = SplitOut(own_share=money(tx.amount - others), people=people)
    links = []
    for link in moved.links:
        mine_is_bill = link.bill_id == tx.id
        links.append(
            LinkOut(
                transaction_id=link.income_id if mine_is_bill else link.bill_id,
                counterparty=None if mine_is_bill else link.bill_counterparty,
                occurred_at=link.income_occurred_at if mine_is_bill else link.bill_occurred_at,
                name=link.participant_name,
                amount=money(link.amount),
            )
        )
    found["links"] = links
    repaid = moved.repaid(tx.id)
    if repaid:
        found["own"] = money(Money(tx.amount.amount - repaid, tx.amount.currency))
    return found


def tx_out(
    tx: Transaction,
    conversion: fx.Conversion | None = None,
    *,
    has_receipt: bool = False,
    moved: Lineage | None = None,
    twin: Transaction | None = None,
    wallets: MappingType[UUID, Wallet] | None = None,
) -> TransactionOut:
    """``wallets`` names the ends of a move and what an expense was paid with; load them
    with ``_wallets_of``."""
    named = wallets or {}
    return TransactionOut(
        id=tx.id,
        direction=tx.direction.value,
        amount=money(tx.amount),
        home=home_out(conversion) if conversion else None,
        occurred_at=tx.occurred_at,
        counterparty=tx.counterparty,
        category_id=tx.category_id,
        category_rule_id=tx.category_rule_id,
        notes=tx.notes,
        status=tx.status.value,
        source=tx.source.value,
        deleted=tx.is_deleted,
        has_receipt=has_receipt,
        duplicate=TwinOut(
            transaction_id=twin.id,
            counterparty=twin.counterparty,
            occurred_at=twin.occurred_at,
            amount=money(twin.amount),
        )
        if twin
        else None,
        from_wallet=wallet_ref(named, tx.from_wallet_id),
        to_wallet=wallet_ref(named, tx.to_wallet_id),
        received=money(tx.received_amount) if tx.received_amount else None,
        paid_with=paid_with_ref(named, tx.paid_with_wallet_id),
        **_moved(tx, moved),
    )


class UserOut(Model):
    telegram_user_id: int
    role: str
    home_currency: str
    # Their CURRENT time zone: it follows where they are. Everything shown in their day
    # uses it.
    timezone: str
    # Where they live, the zone they go back to.
    home_timezone: str
    # What set the current zone: home, phone, chat or trip.
    timezone_source: str
    # When their phone or they last said where they are; None if never.
    timezone_set_at: datetime | None = None
    # Their Telegram name, kept at sign-in; None for someone who hasn't one.
    display_name: str | None = None
    # Whether a Telegram chat is linked, so the bot can message them (Home's "Get started"
    # guide shows it). A demo has none.
    telegram_linked: bool = False


class DemoInfoOut(Model):
    expires_at: datetime
    messages_left: int


class PreferencesOut(Model):
    # Whether the user keeps track of which card paid (off: simple mode).
    track_cards: bool
    # Whether Invest and Travel show in the menu. Null: not decided (hidden; it turns on by
    # itself the first time they use it in chat). False: they turned it off.
    show_invest: bool | None
    show_travel: bool | None


def preferences_out(user: User) -> PreferencesOut:
    return PreferencesOut(
        track_cards=user.track_cards, show_invest=user.show_invest, show_travel=user.show_travel
    )


class MeOut(Model):
    user: UserOut
    csrf_token: str
    preferences: PreferencesOut
    # Set by a sign-in that added the person to a trip with a trip invite.
    joined_trip: UUID | None = None
    # Set for a public-demo account: when it ends and how many chat messages it has left.
    demo: DemoInfoOut | None = None


def me_out(
    user: User,
    csrf: str,
    joined_trip: UUID | None = None,
    demo: demo_cases.DemoUsage | None = None,
) -> MeOut:
    return MeOut(
        user=UserOut(
            telegram_user_id=user.telegram_user_id,
            role=user.role.value,
            home_currency=user.home_currency,
            timezone=user.timezone,
            home_timezone=user.home_timezone,
            timezone_source=user.timezone_source.value,
            timezone_set_at=user.timezone_set_at,
            display_name=user.display_name,
            telegram_linked=user.telegram_chat_id is not None,
        ),
        preferences=preferences_out(user),
        csrf_token=csrf,
        joined_trip=joined_trip,
        demo=(
            DemoInfoOut(
                expires_at=user.demo_expires_at,
                messages_left=demo.messages_left if demo else demo_cases.MESSAGES,
            )
            if user.demo_expires_at
            else None
        ),
    )


class ButtonOut(Model):
    label: str
    data: str


class ReplyOut(Model):
    text: str
    buttons: list[list[ButtonOut]]


def replies_out(replies: list[Reply]) -> list[ReplyOut]:
    return [
        ReplyOut(
            text=r.text,
            buttons=[[ButtonOut(label=b.label, data=b.data) for b in row] for row in r.buttons],
        )
        for r in replies
    ]


def _tz(user: User) -> ZoneInfo:
    return ZoneInfo(user.timezone)


async def _conversions(
    web: WebRuntime, user: User, txs: list[Transaction]
) -> dict[UUID, fx.Conversion]:
    """Home-currency views of the foreign-currency rows, each at its own day's rate."""
    home, tz = user.home_currency, _tz(user)
    foreign = [(t, t.occurred_at.astimezone(tz).date()) for t in txs if t.amount.currency != home]
    found = await fx.rates_for(web.rates, home, ((t.amount.currency, d) for t, d in foreign))
    return {t.id: fx.convert(t.amount, d, home, found) for t, d in foreign}


async def _wallets_of(web: WebRuntime, user: User, txs: list[Transaction]) -> dict[UUID, Wallet]:
    """The user's wallets by id, but only when one of ``txs`` names one: a move's ends, or
    what an expense was paid with."""
    if not any(t.is_move or t.paid_with_wallet_id for t in txs):
        return {}
    return {w.id: w for w in await wallet_cases.list_wallets(web.uow(), user.id)}


async def _out(web: WebRuntime, user: User, tx: Transaction) -> TransactionOut:
    """A bare transaction (no listing extras), with its wallets if it names any."""
    return tx_out(tx, wallets=await _wallets_of(web, user, [tx]))


def _day_start(user: User, day: date) -> datetime:
    return datetime.combine(day, time(), tzinfo=_tz(user))


def _when(user: User, value: str | None, now: datetime) -> datetime:
    """A date (noon local) or full timestamp; now when absent."""
    if value is None:
        return now
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise InvalidInput("dates look like 2026-09-28") from exc
    if parsed.tzinfo is not None:
        return parsed
    if parsed.time() == time() and "T" not in value:
        return datetime.combine(parsed.date(), time(12), tzinfo=_tz(user))
    return parsed.replace(tzinfo=_tz(user))


class ConfigOut(Model):
    bot_username: str
    panels_enabled: bool  # domain panels beside the chat (ADR 0001); off unless PANELS_ENABLED


@router.get("/config")
async def config(web: Runtime) -> ConfigOut:
    """What the sign-in page needs before anyone is signed in."""
    return ConfigOut(
        bot_username=await web.bot_username(), panels_enabled=web.settings.panels_enabled
    )


# --- auth ---------------------------------------------------------------------------


class LoginIn(Model):
    telegram: dict[str, Any]
    invite: str | None = None
    # A trip invite (not an app invite): adds the person to that trip, and may make a
    # guest account for someone with none.
    trip_invite: str | None = None


def _bot_token(web: WebRuntime) -> str:
    token = web.settings.telegram_bot_token
    if token is None:  # pragma: no cover - web is only enabled with Telegram
        raise HTTPException(status_code=404)
    return token.get_secret_value()


async def _log_in(
    web: WebRuntime, telegram: dict[str, Any], invite: str | None, trip_invite: str | None = None
) -> access.LoggedIn:
    now = web.clock()
    try:
        identity = verify_login(telegram, _bot_token(web), now=now)
    except LoginRejected as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    return await _open_session(web, identity, invite, now, trip_invite)


async def _open_session(
    web: WebRuntime,
    identity: TelegramIdentity,
    invite: str | None,
    now: datetime,
    trip_invite: str | None = None,
    *,
    renewable: bool = True,
) -> access.LoggedIn:
    return await access.log_in(
        web.uow(),
        identity.telegram_user_id,
        invite_token=invite,
        defaults=RegisterUser(
            telegram_user_id=identity.telegram_user_id,
            telegram_chat_id=identity.telegram_user_id,
            home_currency=web.settings.default_home_currency,
            timezone=web.settings.default_timezone,
            role=Role.MEMBER,
        ),
        owner_telegram_id=web.settings.admin_telegram_chat_id,
        now=now,
        trip_invite_token=trip_invite,
        display_name=identity.display_name,
        renewable=renewable,
    )


@router.post("/auth/telegram")
async def login(body: LoginIn, request: Request, response: Response, web: Runtime) -> MeOut:
    check_origin(request, web)
    logged_in = await _log_in(web, body.telegram, body.invite, body.trip_invite)
    set_session_cookie(response, web, logged_in.token, lifetime=logged_in.session.span)
    return me_out(logged_in.user, logged_in.session.csrf_token, logged_in.joined_trip)


class WebAppLoginIn(Model):
    init_data: str = Field(min_length=1, max_length=4096)
    # A trip invite, as for the widget sign-in: the Mini App has no other way to carry it.
    trip_invite: str | None = None


@router.post("/auth/webapp")
async def login_webapp(
    body: WebAppLoginIn, request: Request, response: Response, web: Runtime
) -> MeOut:
    """Sign in from inside Telegram (the Mini App), with no widget or phone number."""
    check_origin(request, web)
    now = web.clock()
    try:
        identity = verify_webapp(body.init_data, _bot_token(web), now=now)
    except LoginRejected as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    # The Mini App signs in again from Telegram's launch data whenever its session has ended,
    # and its partitioned cookie is not one to re-send from a later request: so it does not slide.
    logged_in = await _open_session(web, identity, None, now, body.trip_invite, renewable=False)
    set_session_cookie(
        response, web, logged_in.token, embedded=True, lifetime=logged_in.session.span
    )
    return me_out(logged_in.user, logged_in.session.csrf_token, logged_in.joined_trip)


@router.get("/auth/telegram/callback", include_in_schema=False)
async def login_callback(request: Request, web: Runtime) -> Response:
    """The Login Widget's redirect mode: Telegram sends the signed fields here.

    Redirect mode avoids the widget's JavaScript callback, which would need
    'unsafe-eval' in the Content-Security-Policy.
    """
    params = dict(request.query_params)
    invite = params.pop("invite", None)
    trip_invite = params.pop("trip_invite", None)
    try:
        logged_in = await _log_in(web, params, invite, trip_invite)
    except HTTPException:
        return RedirectResponse("/login?error=signin", status_code=303)
    except Forbidden:
        return RedirectResponse("/login?error=access", status_code=303)
    # Someone just added to a trip lands on it.
    where = f"/travel/trips/{logged_in.joined_trip}" if logged_in.joined_trip else "/"
    response = RedirectResponse(where, status_code=303)
    set_session_cookie(response, web, logged_in.token, lifetime=logged_in.session.span)
    return response


_NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}
# Link previews (Telegram's own crawler above all) fetch an address the moment it is sent
# in a chat; a sign-in link must survive that.
_PREVIEW_BOTS = ("telegrambot", "twitterbot", "facebookexternalhit", "slackbot", "discordbot")


@login_link_router.get("/login/link/{token}", include_in_schema=False)
async def login_with_link(token: str, request: Request, web: Runtime) -> Response:
    """The link the bot's ``/web`` sends: signs the person in on whatever browser opens it,
    once, within five minutes, then goes to the app. A link that is unknown, used or expired
    goes to the sign-in page with a note. Nothing here puts the token in a log or an event
    (the access log's path is redacted, see ``infra.logs``)."""
    if any(bot in request.headers.get("user-agent", "").lower() for bot in _PREVIEW_BOTS):
        return Response(status_code=204)  # a preview must not spend the link
    try:
        logged_in = await access.redeem_login_link(web.uow(), token, now=web.clock())
    except Forbidden:
        ops.emit("access", "login_link", ok=False, reason="refused")
        return RedirectResponse("/login?error=link", status_code=303, headers=_NO_STORE)
    ops.set_user(logged_in.user.id)
    ops.emit("access", "login_link", ok=True)
    response = RedirectResponse("/", status_code=303, headers=_NO_STORE)
    set_session_cookie(response, web, logged_in.token, lifetime=logged_in.session.span)
    return response


@router.post("/auth/logout", status_code=204)
async def logout(auth: TripAuth, response: Response, web: Runtime) -> None:
    await access.log_out(web.uow(), auth.token, now=web.clock())
    clear_session_cookie(response)


@router.get("/me")
async def me(auth: TripAuth, web: Runtime) -> MeOut:
    usage = await web.demo.usage(auth.user.id) if auth.user.is_demo and web.demo else None
    return me_out(auth.user, auth.session.csrf_token, demo=usage)


class DemoOut(Model):
    expires_at: datetime


@router.post("/demo")
async def start_demo(request: Request, response: Response, web: Runtime) -> DemoOut:
    """Start a public demo: a private account of the visitor's own, filled with made-up
    data, signed in at once. No auth. 403 ``demo_off`` unless DEMO_ENABLED; a visitor who
    already has a live demo gets that one back, and one signed in as themselves gets 409
    ``signed_in`` (their session is never replaced); 429 past five new demos an hour from one
    address; 503 ``demo_unavailable`` if the account could not be filled (it is erased, no
    cookie is set). No CSRF token is needed (there is no session yet), as for the Telegram
    sign-in; a request from another origin is 400, so 403 only ever means demos are off."""
    try:
        check_origin(request, web)
    except HTTPException as exc:  # 403 here would read as "demos are off"
        raise HTTPException(status_code=400, detail=exc.detail) from exc
    if not web.settings.demo_enabled:
        raise HTTPException(status_code=403, detail=demo_cases.DEMO_OFF)
    token = request.cookies.get(COOKIE)
    if token:
        resolved = await access.resolve_session(web.uow(), token, now=web.clock())
        if resolved is not None and resolved.user.is_demo:
            return DemoOut(expires_at=resolved.session.expires_at)
        if resolved is not None:
            # Someone signed in as themselves keeps their own session: a demo never
            # replaces it (the web sends them Home instead).
            raise HTTPException(status_code=409, detail="signed_in")
    if not web.limits.allow("demo", client_ip(request, web), demo=False):
        raise HTTPException(status_code=429, detail=demo_cases.BUSY)

    async def erase(user: User) -> None:
        await erasure.delete_user_data(
            web.uow, user, chat_thread=thread_id(user.id), store=web.archive, email=None
        )

    try:
        logged_in = await demo_cases.start_demo(web.uow, now=web.clock(), erase=erase)
    except demo_cases.DemoUnavailable as exc:
        raise HTTPException(status_code=503, detail="demo_unavailable") from exc
    set_session_cookie(response, web, logged_in.token, lifetime=demo_cases.DEMO_TTL)
    return DemoOut(expires_at=logged_in.session.expires_at)


class TimezoneIn(Model):
    timezone: str = Field(max_length=64)
    # "phone": the browser's own zone, sent on its own. "manual": the user picked it in
    # Settings (an explicit statement, kept as source "chat").
    source: Literal["phone", "manual"]


class TimezoneOut(Model):
    timezone: str
    home_timezone: str
    timezone_source: str
    timezone_set_at: datetime | None = None
    # Whether the current zone is now a different one than before the call.
    changed: bool


def timezone_out(reported: whereabouts_cases.Reported) -> TimezoneOut:
    user = reported.user
    return TimezoneOut(
        timezone=user.timezone,
        home_timezone=user.home_timezone,
        timezone_source=user.timezone_source.value,
        timezone_set_at=user.timezone_set_at,
        changed=reported.changed,
    )


@router.post("/me/timezone")
async def set_my_timezone(body: TimezoneIn, auth: Auth, web: Runtime) -> TimezoneOut:
    """Say where the user is. A phone that repeats the zone they are in only refreshes
    when it last said so; a new zone is told once on Telegram (not when picked by hand)."""
    phone = body.source == "phone"
    reported = await whereabouts_cases.report_zone(
        web.uow(),
        auth.user.id,
        body.timezone,
        ZoneSource.PHONE if phone else ZoneSource.CHAT,
        web.clock(),
        notify=phone,
    )
    return timezone_out(reported)


@router.post("/me/timezone/home")
async def set_my_timezone_home(auth: Auth, web: Runtime) -> TimezoneOut:
    """Back to the user's home time zone."""
    reported = await whereabouts_cases.report_zone(
        web.uow(), auth.user.id, None, ZoneSource.HOME, web.clock(), notify=False
    )
    return timezone_out(reported)


class InviteOut(Model):
    url: str
    expires_at: datetime


@router.post("/invites")
async def invite(auth: Auth, web: Runtime) -> InviteOut:
    forbid_demo(auth.user, "Inviting people")
    issued = await access.create_invite(web.uow(), auth.user.id, now=web.clock())
    return InviteOut(url=f"{web.origin}/invite/{issued.token}", expires_at=issued.invite.expires_at)


# --- ledger ---------------------------------------------------------------------------


class PageOut(Model):
    items: list[TransactionOut]
    total: int


def _query(
    auth: Authed,
    direction: Direction | None,
    start: date | None,
    end: date | None,
    category_id: UUID | None,
    uncategorized: bool,
    search: str | None,
    status: TransactionStatus | None,
    source: Source | None,
    include_deleted: bool,
    only_deleted: bool,
    sort: SortField,
    descending: bool,
    limit: int,
    offset: int,
    paid_with: str | None = None,
) -> LedgerQuery:
    user = auth.user
    paid_with_id, without = _paid_with_filter(paid_with)
    return LedgerQuery(
        direction=direction,
        start=_day_start(user, start) if start else None,
        end=_day_start(user, end) + timedelta(days=1) if end else None,
        category_id=category_id,
        uncategorized=uncategorized,
        search=search or None,
        status=status,
        source=source,
        paid_with_wallet_id=paid_with_id,
        without_paid_with=without,
        include_deleted=include_deleted,
        only_deleted=only_deleted,
        sort=sort,
        descending=descending,
        limit=limit,
        offset=offset,
    )


def _paid_with_filter(value: str | None) -> tuple[UUID | None, bool]:
    """``paid_with=<wallet id>`` or ``paid_with=none`` (expenses paid with nothing)."""
    if value is None:
        return None, False
    if value.casefold() == "none":
        return None, True
    try:
        return UUID(value), False
    except ValueError:
        raise InvalidInput("paid_with is a wallet id or none") from None


@router.get("/transactions")
async def list_transactions(
    auth: Auth,
    web: Runtime,
    direction: Direction | None = None,
    start: date | None = None,
    end: date | None = None,
    category_id: UUID | None = None,
    uncategorized: bool = False,
    search: Annotated[str | None, Query(max_length=100)] = None,
    status: TransactionStatus | None = None,
    source: Source | None = None,
    include_deleted: bool = False,
    only_deleted: bool = False,
    sort: SortField = SortField.OCCURRED_AT,
    descending: bool = True,
    limit: Annotated[int, Query(ge=1, le=tx_cases.MAX_PAGE)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
    paid_with: Annotated[str | None, Query(max_length=36)] = None,
) -> PageOut:
    query = _query(
        auth, direction, start, end, category_id, uncategorized, search, status, source,
        include_deleted, only_deleted, sort, descending, limit, offset, paid_with,
    )  # fmt: skip
    page = await tx_cases.list_ledger(web.uow(), auth.user.id, query)
    conversions = await _conversions(web, auth.user, page.items)
    ids = [t.id for t in page.items]
    kept = await receipt_cases.with_receipts(web.uow(), auth.user.id, ids)
    moved = await tx_cases.lineage(web.uow(), auth.user.id, ids)
    twins = await duplicate_cases.matches(web.uow(), auth.user, page.items)
    wallets = await _wallets_of(web, auth.user, page.items)
    items = [
        tx_out(
            t,
            conversions.get(t.id),
            has_receipt=t.id in kept,
            moved=moved.get(t.id),
            twin=twins.get(t.id),
            wallets=wallets,
        )
        for t in page.items
    ]
    return PageOut(items=items, total=page.total)


class MerchantSuggestionOut(Model):
    name: str
    category_id: UUID | None  # None when the usual spend has no category
    category: str | None
    amount: MoneyOut  # the amount usually paid
    times: int
    last_on: date


@router.get("/transactions/suggestions")
async def merchant_suggestions(
    auth: Auth,
    web: Runtime,
    q: Annotated[str, Query(max_length=60)] = "",
    direction: Direction = Direction.OUT,
) -> list[MerchantSuggestionOut]:
    """Who the user has paid before that matches what they're typing (the most used
    when nothing is typed), with the usual amount and category, for the entry form."""
    found = await tx_cases.merchant_suggestions(
        web.uow(), auth.user.id, direction, q, now=web.clock()
    )
    names = {c.id: c.name for c in await category_cases.list_categories(web.uow(), auth.user.id)}
    tz = ZoneInfo(auth.user.timezone)
    return [
        MerchantSuggestionOut(
            name=f.name,
            category_id=f.category_id,
            category=names.get(f.category_id) if f.category_id else None,
            amount=money(f.amount),
            times=f.times,
            last_on=f.last.astimezone(tz).date(),
        )
        for f in found
    ]


@router.get("/transactions/{transaction_id}")
async def get_transaction(transaction_id: UUID, auth: Auth, web: Runtime) -> TransactionOut:
    """One transaction with how money moved around it, to follow a repayment's link."""
    tx = await tx_cases.get_transaction(web.uow(), auth.user.id, transaction_id)
    conversions = await _conversions(web, auth.user, [tx])
    kept = await receipt_cases.with_receipts(web.uow(), auth.user.id, [tx.id])
    moved = await tx_cases.lineage(web.uow(), auth.user.id, [tx.id])
    return tx_out(
        tx,
        conversions.get(tx.id),
        has_receipt=tx.id in kept,
        moved=moved.get(tx.id),
        wallets=await _wallets_of(web, auth.user, [tx]),
    )


@router.get("/transactions/{transaction_id}/receipt", include_in_schema=False)
async def receipt(transaction_id: UUID, auth: Auth, web: Runtime) -> RedirectResponse:
    """Send the owner to a link to their receipt that expires in minutes."""
    if web.archive is None:
        raise NotFound("receipts aren't kept on this server")
    url = await receipt_cases.download_link(web.uow(), web.archive, auth.user.id, transaction_id)
    response = RedirectResponse(url, status_code=303)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


class TransactionIn(Model):
    direction: Literal["in", "out"]
    amount: str = Field(max_length=32)
    currency: str | None = Field(None, max_length=3)
    date: str | None = None
    counterparty: str | None = None
    category_id: UUID | None = None
    notes: str | None = None
    # Money out: the wallet it was paid with. Left out, the user's usual card is used if they
    # have one; null means none.
    paid_with_wallet_id: UUID | None = None


IdempotencyKey = Annotated[
    str | None,
    Header(
        alias="Idempotency-Key",
        min_length=8,
        max_length=64,
        pattern=r"^[A-Za-z0-9_-]+$",
        description="A client-made unique key for this entry. Sending the same key again "
        "returns the transaction already recorded (200) instead of recording another.",
    ),
]


@router.post("/transactions", status_code=201, responses={200: {"model": TransactionOut}})
async def create_transaction(
    body: TransactionIn,
    auth: Auth,
    web: Runtime,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> TransactionOut:
    user = auth.user
    said = "paid_with_wallet_id" in body.model_fields_set
    tx, created = await tx_cases.log_transaction_once(
        web.uow(),
        user.id,
        tx_cases.NewTransaction(
            direction=Direction(body.direction),
            amount=Money.of(body.amount, body.currency or user.home_currency),
            occurred_at=_when(user, body.date, web.clock()),
            counterparty=body.counterparty,
            category_id=body.category_id,
            notes=body.notes,
            source=Source.MANUAL,
            paid_with_wallet_id=body.paid_with_wallet_id,
            use_usual_card=not said,
            client_ref=idempotency_key,
        ),
    )
    if not created:
        response.status_code = 200
    return await _out(web, user, tx)


class MoveIn(Model):
    amount: str = Field(max_length=32)
    currency: str | None = Field(None, max_length=3)  # default: the home currency
    to_wallet_id: UUID
    from_wallet_id: UUID | None = None  # default: the main account
    occurred_at: str | None = None  # a date or a full timestamp; default: now
    received_amount: str | None = Field(None, max_length=32)  # what arrived, if not ``amount``
    received_currency: str | None = Field(None, max_length=3)  # default: ``currency``
    notes: str | None = None


@router.post("/moves", status_code=201)
async def create_move(body: MoveIn, auth: Auth, web: Runtime) -> TransactionOut:
    """Record money moved between two of the user's wallets. Nothing is moved for real."""
    user = auth.user
    currency = body.currency or user.home_currency
    received = (
        Money.of(body.received_amount, body.received_currency or currency)
        if body.received_amount
        else None
    )
    tx = await wallet_cases.log_move(
        web.uow(),
        user.id,
        amount=Money.of(body.amount, currency),
        to_wallet_id=body.to_wallet_id,
        from_wallet_id=body.from_wallet_id,
        occurred_at=_when(user, body.occurred_at, web.clock()),
        received_amount=received,
        notes=body.notes,
    )
    return await _out(web, user, tx)


class MoveToIn(Model):
    wallet_id: UUID


@router.post("/transactions/{transaction_id}/move")
async def mark_transaction_as_move(
    transaction_id: UUID, body: MoveToIn, auth: Auth, web: Runtime
) -> TransactionOut:
    """ "This was a move": money out becomes a move from the main account to the wallet, money in a
    move from the wallet to the main account. The category goes; undo brings it back."""
    tx = await wallet_cases.mark_as_move(web.uow(), auth.user.id, transaction_id, body.wallet_id)
    return await _out(web, auth.user, tx)


class TransactionPatch(Model):
    direction: Literal["in", "out"] | None = None
    amount: str | None = Field(None, max_length=32)
    currency: str | None = Field(None, max_length=3)
    date: str | None = None
    counterparty: str | None = None
    category_id: UUID | None = None
    notes: str | None = None
    status: Literal["confirmed", "pending"] | None = None
    # Money out: the wallet it was paid with; null clears it, leaving it out keeps it.
    paid_with_wallet_id: UUID | None = None


class RuleSuggestionOut(Model):
    """Offered after a category correction; nothing changes unless the user accepts."""

    question: str
    pattern: str
    category_id: UUID
    replaces_category_id: UUID | None


class EditedTransactionOut(TransactionOut):
    rule_suggestion: RuleSuggestionOut | None = None


@router.patch("/transactions/{transaction_id}")
async def edit_transaction(
    transaction_id: UUID, body: TransactionPatch, auth: Auth, web: Runtime
) -> EditedTransactionOut:
    user = auth.user
    given = body.model_fields_set
    current = await tx_cases.get_transaction(web.uow(), user.id, transaction_id)
    changes: dict[str, Any] = {}
    if "direction" in given and body.direction:
        changes["direction"] = Direction(body.direction)
    if ("amount" in given and body.amount) or ("currency" in given and body.currency):
        changes["amount"] = Money.of(
            body.amount or str(current.amount.amount), body.currency or current.amount.currency
        )
    if "date" in given and body.date:
        changes["occurred_at"] = _when(user, body.date, web.clock())
    for field in ("counterparty", "category_id", "notes", "paid_with_wallet_id"):
        if field in given:
            changes[field] = getattr(body, field)
    if "status" in given and body.status:
        changes["status"] = TransactionStatus(body.status)
    tx = await tx_cases.edit_transaction(
        web.uow(), user.id, transaction_id, tx_cases.TransactionChanges(**changes)
    )
    out = EditedTransactionOut(**(await _out(web, user, tx)).model_dump())
    if tx.category_id != current.category_id:
        offer = await rule_cases.suggest_rule(web.uow(), user.id, tx)
        if offer is not None:
            out.rule_suggestion = RuleSuggestionOut(
                question=offer.question,
                pattern=offer.pattern,
                category_id=offer.category.id,
                replaces_category_id=offer.replaces.id if offer.replaces else None,
            )
    return out


@router.delete("/transactions/{transaction_id}")
async def delete_transaction(transaction_id: UUID, auth: Auth, web: Runtime) -> TransactionOut:
    tx = await tx_cases.delete_transaction(web.uow(), auth.user.id, transaction_id)
    return await _out(web, auth.user, tx)


@router.post("/transactions/{transaction_id}/restore")
async def restore_transaction(transaction_id: UUID, auth: Auth, web: Runtime) -> TransactionOut:
    tx = await tx_cases.restore_transaction(web.uow(), auth.user.id, transaction_id)
    return await _out(web, auth.user, tx)


class OtherIn(Model):
    other_id: UUID


class MergedOut(Model):
    kept: TransactionOut
    removed: TransactionOut


@router.post("/transactions/{transaction_id}/merge")
async def merge_duplicates(
    transaction_id: UUID, body: OtherIn, auth: Auth, web: Runtime
) -> MergedOut:
    """Two records of one payment become one: the other is deleted (and restorable)."""
    merged = await duplicate_cases.merge(web.uow, auth.user.id, transaction_id, body.other_id)
    return MergedOut(
        kept=await _out(web, auth.user, merged.kept),
        removed=await _out(web, auth.user, merged.removed),
    )


@router.post("/transactions/{transaction_id}/not-duplicate", status_code=204)
async def not_duplicate(transaction_id: UUID, body: OtherIn, auth: Auth, web: Runtime) -> None:
    """Two payments after all: never flag this pair again."""
    await duplicate_cases.dismiss(
        web.uow(), auth.user.id, transaction_id, body.other_id, now=web.clock()
    )


class IdsIn(Model):
    ids: list[UUID] = Field(min_length=1, max_length=tx_cases.MAX_BULK)


class IdsOut(Model):
    ids: list[UUID]


@router.post("/transactions/bulk-delete")
async def bulk_delete(body: IdsIn, auth: Auth, web: Runtime) -> IdsOut:
    changed = await tx_cases.bulk_delete(web.uow(), auth.user.id, body.ids)
    return IdsOut(ids=[t.id for t in changed])


@router.post("/transactions/bulk-restore")
async def bulk_restore(body: IdsIn, auth: Auth, web: Runtime) -> IdsOut:
    changed = await tx_cases.bulk_restore(web.uow(), auth.user.id, body.ids)
    return IdsOut(ids=[t.id for t in changed])


class UndoOut(Model):
    undone: str
    transaction: TransactionOut


@router.post("/undo")
async def undo(auth: Auth, web: Runtime) -> UndoOut:
    result = await tx_cases.undo_last(web.uow(), auth.user.id)
    return UndoOut(
        undone=result.undone.value, transaction=await _out(web, auth.user, result.transaction)
    )


async def ledger_csv(
    web: WebRuntime, auth: Authed, query_at: Callable[[int, int], LedgerQuery] | None = None
) -> str:
    """The ledger CSV for the transactions ``query_at(limit, offset)`` asks for (the latest
    ones, deleted left out, unless said), at most ``EXPORT_LIMIT`` of them. Also the
    ledger.csv in "Export all my data"."""
    user = auth.user

    def latest(limit: int, offset: int) -> LedgerQuery:
        return _query(
            auth, None, None, None, None, False, None, None, None, False, False,
            SortField.OCCURRED_AT, True, limit, offset,
        )  # fmt: skip

    ask = query_at or latest
    rows: list[Transaction] = []
    offset = 0
    while len(rows) < EXPORT_LIMIT:
        page = await tx_cases.list_ledger(web.uow(), user.id, ask(tx_cases.MAX_PAGE, offset))
        rows += page.items
        offset += len(page.items)
        if not page.items or offset >= page.total:
            break
    cats = await category_cases.list_categories(web.uow(), user.id)
    rows = rows[:EXPORT_LIMIT]
    conversions = await _conversions(web, user, rows)
    wallets_by_id = await _wallets_of(web, user, rows)
    return to_csv(
        rows, {c.id: c for c in cats}, _tz(user), user.home_currency, conversions, wallets_by_id
    )


@router.get("/export.csv")
async def export_csv(
    auth: Auth,
    web: Runtime,
    direction: Direction | None = None,
    start: date | None = None,
    end: date | None = None,
    category_id: UUID | None = None,
    uncategorized: bool = False,
    search: Annotated[str | None, Query(max_length=100)] = None,
    status: TransactionStatus | None = None,
    source: Source | None = None,
    include_deleted: bool = False,
    only_deleted: bool = False,
    sort: SortField = SortField.OCCURRED_AT,
    descending: bool = True,
    paid_with: Annotated[str | None, Query(max_length=36)] = None,
) -> Response:
    body = await ledger_csv(
        web,
        auth,
        lambda limit, offset: _query(
            auth, direction, start, end, category_id, uncategorized, search, status, source,
            include_deleted, only_deleted, sort, descending, limit, offset, paid_with,
        ),
    )  # fmt: skip
    stamp = web.clock().astimezone(_tz(auth.user)).strftime("%Y%m%d")
    return Response(
        content=body,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="nexus-ledger-{stamp}.csv"'},
    )


# --- summary, categories, IOUs --------------------------------------------------------


class TotalOut(Model):
    direction: str
    total: MoneyOut  # home currency, foreign amounts converted at their day's rate
    count: int
    converted: list[MoneyOut]  # foreign originals included in total
    unconverted: list[MoneyOut]  # foreign amounts left out: no rate available


class CategoryTotalOut(Model):
    category_id: UUID | None
    category_name: str | None
    total: MoneyOut
    count: int


class SummaryOut(Model):
    start: date
    end: date
    currency: str
    totals: list[TotalOut]  # money out, then money in; moves between wallets are in neither
    by_category: list[CategoryTotalOut]
    # Over the same period, in the home currency (see ``application/wallet_figures.py``).
    put_away: MoneyOut  # net moved into savings and investment wallets
    saving_rate: float | None  # put_away / money in (0.24 is 24%); null without money in
    total_out: MoneyOut  # spending, plus moved from the main account to anything but a card


@router.get("/summary")
async def summary(
    auth: Auth, web: Runtime, start: date | None = None, end: date | None = None
) -> SummaryOut:
    user = auth.user
    today = web.clock().astimezone(_tz(user)).date()
    first = start or today.replace(day=1)
    last = end or today
    begins, ends = _day_start(user, first), _day_start(user, last) + timedelta(days=1)
    result = await tx_cases.summarize_in_home(web.uow(), web.rates, user, begins, ends)
    # Not only for whole months: the figures hold for any period, and the rate is simply
    # put away over the money in of that same period.
    figures = await figure_cases.wallet_figures(web.uow, web.rates, user, begins, ends)
    return SummaryOut(
        start=first,
        end=last,
        currency=result.currency,
        totals=[
            TotalOut(
                direction=t.direction.value,
                total=money(t.total),
                count=t.count,
                converted=[money(m) for m in t.converted],
                unconverted=[money(m) for m in t.unconverted],
            )
            for t in result.totals
        ],
        by_category=[
            CategoryTotalOut(
                category_id=c.category_id,
                category_name=c.category_name,
                total=money(c.total),
                count=c.count,
            )
            for c in result.spending_by_category
        ],
        put_away=money(figures.put_away),
        saving_rate=float(figures.saving_rate) if figures.saving_rate is not None else None,
        total_out=money(figures.total_out),
    )


class MonthSpendOut(Model):
    month: date  # its first day
    spent: MoneyOut
    to_date: bool  # the current month, so far


class SpendingOut(Model):
    currency: str
    months: list[MonthSpendOut]  # oldest first, ending with this month so far
    last_month_to_date: MoneyOut  # last month's spending up to the same day
    budget: MoneyOut | None  # the overall monthly budget, when one is set


def _month_start(day: date, back: int = 0) -> date:
    index = day.year * 12 + day.month - 1 - back
    return date(index // 12, index % 12 + 1, 1)


@router.get("/spending/months")
async def spending_months(
    auth: Auth, web: Runtime, count: Annotated[int, Query(ge=1, le=12)] = 6
) -> SpendingOut:
    """Money out per month in the home currency, for Home's chart: the last ``count``
    months ending with this one so far, last month to the same day, and the overall
    budget."""
    user = auth.user
    today = web.clock().astimezone(_tz(user)).date()
    months = []
    for back in range(count - 1, -1, -1):
        first = _month_start(today, back)
        end = _month_start(today, back - 1) if back else today + timedelta(days=1)
        result = await tx_cases.summarize_in_home(
            web.uow(), web.rates, user, _day_start(user, first), _day_start(user, end)
        )
        months.append(MonthSpendOut(month=first, spent=money(result.out.total), to_date=not back))
    previous = _month_start(today, 1)
    same_day = min(today.day, (_month_start(today) - timedelta(days=1)).day)
    last = await tx_cases.summarize_in_home(
        web.uow(),
        web.rates,
        user,
        _day_start(user, previous),
        _day_start(user, previous.replace(day=same_day) + timedelta(days=1)),
    )
    async with web.uow() as tx:
        budgets = await tx.planning.list_budgets(user.id)
    overall = next(
        (b for b in budgets if b.is_overall and b.limit.currency == user.home_currency), None
    )
    return SpendingOut(
        currency=user.home_currency,
        months=months,
        last_month_to_date=money(last.out.total),
        budget=money(overall.limit) if overall else None,
    )


class CategoryOut(Model):
    id: UUID
    name: str


def category_out(c: Category) -> CategoryOut:
    return CategoryOut(id=c.id, name=c.name)


@router.get("/categories")
async def categories(auth: Auth, web: Runtime) -> list[CategoryOut]:
    cats = await category_cases.list_categories(web.uow(), auth.user.id)
    return [category_out(c) for c in cats]


class CategoryIn(Model):
    name: str = Field(min_length=1, max_length=100)


@router.post("/categories", status_code=201)
async def create_category(body: CategoryIn, auth: Auth, web: Runtime) -> CategoryOut:
    return category_out(await category_cases.create_category(web.uow(), auth.user.id, body.name))


@router.patch("/categories/{category_id}")
async def edit_category(
    category_id: UUID, body: CategoryIn, auth: Auth, web: Runtime
) -> CategoryOut:
    return category_out(
        await category_cases.rename_category(web.uow(), auth.user.id, category_id, body.name)
    )


class MergeIn(Model):
    into_id: UUID


class MergeOut(Model):
    moved: int
    into: CategoryOut


@router.post("/categories/{category_id}/merge")
async def merge_category(category_id: UUID, body: MergeIn, auth: Auth, web: Runtime) -> MergeOut:
    merged = await category_cases.merge_category(
        web.uow(), auth.user.id, category_id, body.into_id, now=web.clock()
    )
    return MergeOut(moved=merged.moved, into=category_out(merged.into))


@router.delete("/categories/{category_id}")
async def delete_category(
    category_id: UUID, auth: Auth, web: Runtime, move_to: UUID | None = None
) -> MergeOut:
    """Delete a category; its expenses and rules move to ``move_to`` (default: Other)."""
    deleted = await category_cases.delete_category(
        web.uow(), auth.user.id, category_id, move_to, now=web.clock()
    )
    return MergeOut(moved=deleted.moved, into=category_out(deleted.into))


class WalletOut(Model):
    id: UUID
    name: str
    kind: str
    match_words: list[str]
    # A card's details (all optional, null for other wallets); never more than four digits.
    issuer: str | None = None
    product: str | None = None
    network: str | None = None  # visa, mastercard, amex or other
    last4: str | None = None
    usual: bool = False  # the card new expenses are paid with when none is said


def wallet_out(w: Wallet, usual: UUID | None = None) -> WalletOut:
    """``usual`` is the user's usual card (``User.usual_card_wallet_id``)."""
    return WalletOut(
        id=w.id,
        name=w.name,
        kind=w.kind.value,
        match_words=list(w.match_words),
        issuer=w.issuer,
        product=w.product,
        network=w.network.value if w.network else None,
        last4=w.last4,
        usual=usual is not None and usual == w.id,
    )


class WalletSavedOut(WalletOut):
    # Only present when a card number longer than four digits was given: the rest was
    # dropped. (Left out otherwise: these routes set ``response_model_exclude_unset``.)
    note: str | None = None


def wallet_saved(w: Wallet, user: User, longer: bool) -> WalletSavedOut:
    extra = {"note": wallet_rules.LAST4_KEPT} if longer else {}
    return WalletSavedOut(**wallet_out(w, user.usual_card_wallet_id).model_dump(), **extra)


@router.get("/wallets")
async def wallets(auth: Auth, web: Runtime) -> list[WalletOut]:
    """The user's wallets, The main account first."""
    usual = auth.user.usual_card_wallet_id
    return [wallet_out(w, usual) for w in await wallet_cases.list_wallets(web.uow(), auth.user.id)]


class UsualCardIn(Model):
    wallet_id: UUID | None


@router.put("/wallets/usual-card", status_code=204)
async def set_usual_card(body: UsualCardIn, auth: Auth, web: Runtime) -> Response:
    """The card new expenses are paid with when none is said (``null`` for none). 422 if it
    isn't the user's wallet, or is an investment or savings wallet."""
    await wallet_cases.set_usual_card(web.uow(), auth.user.id, body.wallet_id)
    return Response(status_code=204)


class WalletSpendOut(Model):
    month: str  # YYYY-MM
    total: MoneyOut  # home currency
    count: int


@router.get("/wallets/{wallet_id}/spend")
async def wallet_spend(
    wallet_id: UUID, auth: Auth, web: Runtime, month: Annotated[str | None, Query()] = None
) -> WalletSpendOut:
    """Confirmed money out paid with the wallet in a month (this one by default, in the
    user's time zone), in the home currency, converted as in the summaries. A card's
    spending, as it was charged: what friends paid back on a split is not taken off."""
    user = auth.user
    today = web.clock().astimezone(_tz(user)).date()
    first = _month_of(month, today)
    spent = await wallet_cases.spend_with(
        web.uow(),
        web.rates,
        user,
        wallet_id,
        _day_start(user, first),
        _day_start(user, _month_start(first, -1)),
    )
    return WalletSpendOut(month=f"{first:%Y-%m}", total=money(spent.total), count=spent.count)


def _month_of(value: str | None, today: date) -> date:
    """The first day of the month ``value`` (YYYY-MM) names, this month if none; refused if
    it isn't a month or is still to come."""
    if value is None:
        return today.replace(day=1)
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", value):
        raise InvalidInput("month looks like 2026-09")
    first = date(int(value[:4]), int(value[5:]), 1)
    if first > today.replace(day=1):
        raise InvalidInput("that month hasn't started yet")
    return first


class LikelyMoveOut(Model):
    transaction: TransactionOut
    wallet: WalletOut | None  # where it would go; null when only the pattern suggests a move
    reason: str


@router.get("/wallets/likely-moves")
async def likely_moves(auth: Auth, web: Runtime) -> list[LikelyMoveOut]:
    """Entries from the last six months that may really have been moves. Nothing is
    changed: convert one with ``POST /transactions/{id}/move``."""
    found = await wallet_cases.likely_moves(web.uow(), auth.user.id, now=web.clock())
    return [
        LikelyMoveOut(
            transaction=await _out(web, auth.user, f.transaction),
            wallet=wallet_out(f.wallet) if f.wallet else None,
            reason=f.reason,
        )
        for f in found
    ]


class WalletIn(Model):
    name: str = Field(min_length=1, max_length=100)
    kind: str = Field(max_length=20)
    match_words: list[str] = Field(default=[], max_length=wallet_cases.MAX_MATCH_WORDS)
    # A card's details, all optional. More than four digits of a card number are cut to the
    # last four (and the response says so); anything but digits is refused.
    issuer: str | None = Field(None, max_length=wallet_rules.MAX_ISSUER)
    product: str | None = Field(None, max_length=wallet_rules.MAX_PRODUCT)
    network: str | None = Field(None, max_length=20)
    last4: str | None = Field(None, max_length=40)


@router.post("/wallets", status_code=201, response_model_exclude_unset=True)
async def create_wallet(body: WalletIn, auth: Auth, web: Runtime) -> WalletSavedOut:
    digits = wallet_rules.clean_last4(body.last4)
    made = await wallet_cases.add_wallet(
        web.uow(),
        auth.user.id,
        body.name,
        body.kind,
        body.match_words,
        issuer=body.issuer,
        product=body.product,
        network=body.network,
        last4=digits.digits,
    )
    return wallet_saved(made, auth.user, digits.longer)


class WalletPatch(Model):
    name: str | None = Field(None, min_length=1, max_length=100)
    kind: str | None = Field(None, max_length=20)
    match_words: list[str] | None = Field(None, max_length=wallet_cases.MAX_MATCH_WORDS)
    # Card details: null clears one, leaving it out keeps it.
    issuer: str | None = Field(None, max_length=wallet_rules.MAX_ISSUER)
    product: str | None = Field(None, max_length=wallet_rules.MAX_PRODUCT)
    network: str | None = Field(None, max_length=20)
    last4: str | None = Field(None, max_length=40)


@router.patch("/wallets/{wallet_id}", response_model_exclude_unset=True)
async def edit_wallet(
    wallet_id: UUID, body: WalletPatch, auth: Auth, web: Runtime
) -> WalletSavedOut:
    given = body.model_fields_set
    digits = wallet_rules.clean_last4(body.last4 if "last4" in given else None)
    details: dict[str, Any] = {
        field: getattr(body, field) for field in ("issuer", "product", "network") if field in given
    }
    if "last4" in given:
        details["last4"] = digits.digits
    updated = await wallet_cases.update_wallet(
        web.uow(),
        auth.user.id,
        wallet_id,
        name=body.name if "name" in given else None,
        kind=body.kind if "kind" in given else None,
        match_words=body.match_words if "match_words" in given else None,
        **details,
    )
    return wallet_saved(updated, auth.user, digits.longer)


class WalletDeletedOut(Model):
    moved: int  # moves now pointing at ``into``
    removed: int  # moves between the two wallets, dropped as they'd be from a wallet to itself
    bills: int  # scheduled payments to it, now pointing at ``into``
    into: WalletOut | None  # null when the wallet had no moves or scheduled payments


@router.delete("/wallets/{wallet_id}")
async def delete_wallet(
    wallet_id: UUID, auth: Auth, web: Runtime, move_to: UUID | None = None
) -> WalletDeletedOut:
    """Delete a wallet. Its moves, if any, need ``move_to``: another wallet to point at."""
    deleted = await wallet_cases.delete_wallet(
        web.uow(), auth.user.id, wallet_id, move_to, now=web.clock()
    )
    return WalletDeletedOut(
        moved=deleted.moved,
        removed=deleted.removed,
        bills=deleted.bills,
        into=wallet_out(deleted.into) if deleted.into else None,
    )


class WalletPreviewOut(Model):
    moved: int  # moves that would point at ``move_to``
    removed: int  # moves between the two wallets, which would be dropped
    bills: int  # scheduled payments to it that would point at ``move_to``


@router.get("/wallets/{wallet_id}/delete-preview")
async def delete_wallet_preview(
    wallet_id: UUID, auth: Auth, web: Runtime, move_to: UUID | None = None
) -> WalletPreviewOut:
    """What deleting the wallet (with the same ``move_to``) would do, without doing it."""
    preview = await wallet_cases.preview_delete_wallet(web.uow(), auth.user.id, wallet_id, move_to)
    return WalletPreviewOut(moved=preview.moved, removed=preview.removed, bills=preview.bills)


class RuleOut(Model):
    id: UUID
    pattern: str
    category_id: UUID
    category_name: str
    explanation: str


def rule_out(view: rule_cases.RuleView) -> RuleOut:
    return RuleOut(
        id=view.rule.id,
        pattern=view.rule.pattern,
        category_id=view.category.id,
        category_name=view.category.name,
        explanation=view.rule.explanation,
    )


@router.get("/category-rules")
async def category_rules(auth: Auth, web: Runtime) -> list[RuleOut]:
    return [rule_out(v) for v in await rule_cases.list_rules(web.uow(), auth.user.id)]


class RuleIn(Model):
    pattern: str = Field(min_length=1, max_length=100)
    category_id: UUID


@router.put("/category-rules", status_code=204)
async def set_category_rule(body: RuleIn, auth: Auth, web: Runtime) -> None:
    """Add a rule, or change the category of the rule for this pattern."""
    await rule_cases.set_rule(web.uow(), auth.user, body.pattern, body.category_id, now=web.clock())


class AcceptRuleIn(Model):
    transaction_id: UUID


@router.post("/category-rules/accept", status_code=204)
async def accept_rule(body: AcceptRuleIn, auth: Auth, web: Runtime) -> None:
    """The user accepted the rule offered after correcting this transaction."""
    await rule_cases.accept_suggestion(web.uow(), auth.user, body.transaction_id, now=web.clock())


@router.delete("/category-rules/{rule_id}", status_code=204)
async def remove_category_rule(rule_id: UUID, auth: Auth, web: Runtime) -> None:
    await rule_cases.remove_rule(web.uow(), auth.user.id, rule_id, now=web.clock())


# --- statement import ----------------------------------------------------------------


class LayoutIn(Model):
    """Which column holds what, by position in the header row."""

    date: int = Field(ge=0)
    description: list[int] = Field(min_length=1, max_length=3)
    amount: int | None = Field(None, ge=0)
    debit: int | None = Field(None, ge=0)
    credit: int | None = Field(None, ge=0)
    currency: int | None = Field(None, ge=0)
    date_order: DateOrder = DateOrder.DMY
    sign: AmountSign = AmountSign.NEGATIVE_IS_OUT

    def mapping(self) -> Mapping:
        return Mapping(
            date=self.date,
            description=tuple(self.description),
            amount=self.amount,
            debit=self.debit,
            credit=self.credit,
            currency=self.currency,
            date_order=self.date_order,
            sign=self.sign,
        )


def layout_out(m: Mapping) -> LayoutIn:
    return LayoutIn(
        date=m.date,
        description=list(m.description),
        amount=m.amount,
        debit=m.debit,
        credit=m.credit,
        currency=m.currency,
        date_order=m.date_order,
        sign=m.sign,
    )


CSV_CHARS = 2_100_000


class PreviewIn(Model):
    csv: str = Field(min_length=1, max_length=CSV_CHARS)
    layout: LayoutIn | None = None


class MatchOut(Model):
    date: date
    description: str | None
    amount: str


class PreviewRowOut(Model):
    index: int
    verdict: Verdict
    cells: list[str]
    date: date | None
    description: str
    amount: str | None
    currency: str | None
    direction: Direction | None
    category: str | None  # null for a proposed move
    problem: str | None
    matches: MatchOut | None
    # Proposed as a move because the description names a wallet: money out goes from
    # the main account to ``move_to``; money in comes from ``move_from`` to the main account.
    move_to: WalletOut | None = None
    move_from: WalletOut | None = None


class PreviewOut(Model):
    headers: list[str]
    layout: LayoutIn | None
    saved_as: str | None
    rows: list[PreviewRowOut]


@router.post("/imports/preview")
async def preview_import(body: PreviewIn, auth: Auth, web: Runtime) -> PreviewOut:
    limit(web, auth, "import")
    shown = await statement_cases.preview(
        web.uow, auth.user, body.csv, body.layout.mapping() if body.layout else None
    )
    tz = ZoneInfo(auth.user.timezone)
    return PreviewOut(
        headers=shown.table.headers,
        layout=layout_out(shown.mapping) if shown.mapping else None,
        saved_as=shown.saved_as,
        rows=[
            PreviewRowOut(
                index=p.row.index,
                verdict=p.verdict,
                cells=p.row.raw,
                date=p.row.day,
                description=p.row.description,
                amount=str(p.money.amount) if p.money else None,
                currency=p.money.currency if p.money else None,
                direction=p.row.direction,
                category=p.category,
                move_to=wallet_out(p.move_to) if p.move_to else None,
                move_from=wallet_out(p.move_from) if p.move_from else None,
                problem=p.row.problem,
                matches=MatchOut(
                    date=p.matches.occurred_at.astimezone(tz).date(),
                    description=p.matches.counterparty,
                    amount=str(p.matches.amount.amount),
                )
                if p.matches
                else None,
            )
            for p in shown.rows
        ],
    )


PDF_SECONDS = 30
PDF_BASE64_CHARS = 14_000_000  # a 10 MB PDF, base64-encoded


class PdfIn(Model):
    pdf: str = Field(min_length=1, max_length=PDF_BASE64_CHARS)  # base64
    password: str | None = Field(None, max_length=200)


class PdfOut(Model):
    needs_password: bool = False
    wrong_password: bool = False
    csv: str | None = None
    layout: LayoutIn | None = None
    kind: str | None = None
    statement_date: date | None = None
    rows: int = 0
    reconciles: bool | None = None
    scanned: bool = False  # read from pictures of the pages: worth checking row by row


@router.post("/imports/pdf")
async def read_pdf_statement(body: PdfIn, auth: Auth, web: Runtime) -> PdfOut:
    """A PDF statement's transactions as CSV, previewed and imported like any CSV. A
    scanned one is read page by page by the photo model first. The PDF, its password
    and a scan's text are only held for this request."""
    limit(web, auth, "import")
    try:
        data = base64.b64decode(body.pdf, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidInput("that file didn't arrive whole; try again") from exc
    try:
        # A crafted PDF can be slow to read; the request gives up rather than hang.
        lines, pages = await asyncio.wait_for(
            asyncio.to_thread(pdf_text, data, body.password, page_break=PAGE_BREAK), PDF_SECONDS
        )
    except TimeoutError as exc:
        raise InvalidInput("that PDF took too long to read") from exc
    except PasswordNeeded as locked:
        return PdfOut(needs_password=True, wrong_password=locked.wrong)
    scanned = statement_cases.looks_scanned(lines, pages)
    if scanned:
        if web.scans is None:
            raise InvalidInput(
                "that PDF is a scan, and reading scans isn't set up. Your bank's CSV export "
                "will work instead"
            )
        await demo_use(web, auth, demo_cases.Use.PHOTO)
        try:
            images = await asyncio.wait_for(
                asyncio.to_thread(page_images, data, body.password), PDF_SECONDS
            )
        except TimeoutError as exc:
            raise InvalidInput("that PDF took too long to read") from exc
        lines = await statement_cases.read_scan(web.scans, images)
    found = statement_cases.read_pdf(lines, scanned=scanned)
    return PdfOut(
        csv=found.csv,
        layout=layout_out(statement_cases.PDF_LAYOUT),
        kind=found.kind.value,
        statement_date=found.statement_date,
        rows=found.rows,
        reconciles=found.reconciles,
        scanned=found.scanned,
    )


class RowMoveIn(Model):
    row: int = Field(ge=0)
    # The wallet to move it to (money out) or from (money in); null: an ordinary entry.
    as_move: UUID | None = None


class ImportIn(Model):
    csv: str = Field(min_length=1, max_length=CSV_CHARS)
    layout: LayoutIn
    include: list[int] = Field(min_length=1, max_length=5000)
    # Which ticked rows are moves, as the preview proposed or the user changed it. A row
    # that isn't listed is an ordinary entry.
    moves: list[RowMoveIn] = Field(default=[], max_length=5000)
    file_name: str = Field(min_length=1, max_length=200)
    save_as: str | None = Field(None, min_length=1, max_length=60)
    # The card (or other wallet) every expense of this import was paid with. Money in and
    # moves are not. Left out or null: none (the usual card is not applied to imports).
    paid_with_wallet_id: UUID | None = None


class ImportOut(Model):
    id: UUID
    file_name: str
    added: int
    created_at: datetime
    undone_at: datetime | None = None


class ImportedOut(ImportOut):
    skipped: int


def import_out(record: StatementImport) -> ImportOut:
    return ImportOut(
        id=record.id,
        file_name=record.file_name,
        added=len(record.transaction_ids),
        created_at=record.created_at,
        undone_at=record.undone_at,
    )


@router.post("/imports", status_code=201)
async def import_statement(body: ImportIn, auth: Auth, web: Runtime) -> ImportedOut:
    limit(web, auth, "import")
    done = await statement_cases.confirm(
        web.uow,
        auth.user,
        body.csv,
        body.layout.mapping(),
        set(body.include),
        file_name=body.file_name,
        save_as=body.save_as,
        moves={m.row: m.as_move for m in body.moves if m.as_move is not None},
        paid_with=body.paid_with_wallet_id,
        now=web.clock(),
    )
    return ImportedOut(**import_out(done.record).model_dump(), skipped=done.skipped)


@router.get("/imports")
async def imports(auth: Auth, web: Runtime) -> list[ImportOut]:
    return [import_out(r) for r in await statement_cases.list_imports(web.uow(), auth.user.id)]


@router.post("/imports/{import_id}/undo")
async def undo_statement_import(import_id: UUID, auth: Auth, web: Runtime) -> dict[str, int]:
    removed = await statement_cases.undo_import(web.uow(), auth.user.id, import_id, now=web.clock())
    return {"removed": removed}


class LayoutOut(Model):
    id: UUID
    name: str


@router.get("/imports/layouts")
async def import_layouts(auth: Auth, web: Runtime) -> list[LayoutOut]:
    saved = await statement_cases.list_layouts(web.uow(), auth.user.id)
    return [LayoutOut(id=s.id, name=s.name) for s in saved]


@router.delete("/imports/layouts/{layout_id}", status_code=204)
async def forget_import_layout(layout_id: UUID, auth: Auth, web: Runtime) -> None:
    await statement_cases.forget_layout(web.uow(), auth.user.id, layout_id)


# --- what Nexus remembers ------------------------------------------------------------


class MemoryOut(Model):
    id: UUID
    kind: str
    text: str
    happened_on: date | None
    updated_at: datetime


@router.get("/memories")
async def memories(auth: Auth, web: Runtime) -> list[MemoryOut]:
    found = await memory_cases.list_memories(web.uow(), auth.user.id)
    return [
        MemoryOut(
            id=m.id,
            kind=m.kind.value,
            text=m.text,
            happened_on=m.happened_on,
            updated_at=m.updated_at,
        )
        for m in found
    ]


@router.delete("/memories/{memory_id}", status_code=204)
async def forget_memory(memory_id: UUID, auth: Auth, web: Runtime) -> None:
    await memory_cases.forget(web.uow(), auth.user.id, memory_id)


@router.delete("/memories", status_code=204)
async def forget_everything(auth: Auth, web: Runtime) -> None:
    await memory_cases.forget_all(web.uow(), auth.user.id)


@router.get("/transactions/{transaction_id}/category-explanation")
async def category_explanation(transaction_id: UUID, auth: Auth, web: Runtime) -> dict[str, str]:
    result = await rule_cases.explain(web.uow(), auth.user.id, transaction_id)
    return {"text": result.text}


class IouOut(Model):
    split_id: UUID
    transaction_id: UUID
    participant_name: str
    share: MoneyOut
    outstanding: MoneyOut
    expense_occurred_at: datetime


@router.get("/ious")
async def ious(auth: Auth, web: Runtime) -> list[IouOut]:
    open_ious = await split_cases.list_open_ious(web.uow(), auth.user.id)
    return [
        IouOut(
            split_id=i.split.id,
            transaction_id=i.split.transaction_id,
            participant_name=i.split.participant_name,
            share=money(i.split.share),
            outstanding=money(i.outstanding),
            expense_occurred_at=i.expense_occurred_at,
        )
        for i in open_ious
    ]


@router.post("/ious/{split_id}/repaid", status_code=204)
async def iou_repaid(split_id: UUID, auth: Auth, web: Runtime) -> None:
    """Paid back in full, today; deleting the money-in transaction undoes it."""
    await split_cases.mark_repaid(web.uow, auth.user.id, split_id, now=web.clock())


# --- budgets --------------------------------------------------------------------------


class BudgetOut(Model):
    id: UUID
    category_id: UUID | None
    name: str
    limit: MoneyOut
    spent: MoneyOut
    remaining: MoneyOut
    percent: int
    unconverted: list[MoneyOut]


@router.get("/budgets")
async def budgets(
    auth: Auth,
    web: Runtime,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None,
) -> list[BudgetOut]:
    """Each budget against this month's spending, or against ``month`` (``2026-10``,
    not a future one) at today's limits."""
    user = auth.user
    now = web.clock()
    first: date | None = None
    if month:
        try:
            first = date.fromisoformat(f"{month}-01")
        except ValueError as exc:
            raise InvalidInput("month must be a real month, like 2026-10") from exc
        if first > now.astimezone(_tz(user)).date().replace(day=1):
            raise InvalidInput("month can't be in the future")
    statuses = await budget_cases.budget_statuses(web.uow, web.rates, user, now=now, month=first)
    return [
        BudgetOut(
            id=s.budget.id,
            category_id=s.budget.category_id,
            name=s.name,
            limit=money(s.budget.limit),
            spent=money(s.spent),
            remaining=money(s.remaining),
            percent=s.percent,
            unconverted=[money(m) for m in s.unconverted],
        )
        for s in statuses
    ]


class MonthPlanOut(Model):
    """Left to spend this month: income - total_out - still_due_out (home currency)."""

    currency: str
    total_out: MoneyOut  # spent so far, plus moved from the main account to anything but a card
    left_to_spend: MoneyOut  # can be negative
    still_due_out: MoneyOut  # bills, subscriptions and trip set-asides still ahead this month
    income: MoneyOut  # received so far, plus salary still due before month end
    budget_left: MoneyOut | None  # overall budget less spending so far; null without one
    tighter: Literal["budget", "left_to_spend"] | None  # the lower of the two; null w/o budget
    plan_warning: str | None  # the budget plus scheduled moves outgrow usual income
    skipped: list[str]  # scheduled items left out for want of an amount or a rate


@router.get("/budgets/month")
async def budgets_month(auth: Auth, web: Runtime) -> MonthPlanOut:
    """Where this month stands. Separate from ``/budgets``, whose list shape stays."""
    plan = await figure_cases.month_plan(web.uow, web.rates, auth.user, now=web.clock())
    return MonthPlanOut(
        currency=plan.currency,
        total_out=money(plan.total_out),
        left_to_spend=money(plan.left_to_spend),
        still_due_out=money(plan.still_due_out),
        income=money(plan.income),
        budget_left=money(plan.budget_left) if plan.budget_left is not None else None,
        tighter=plan.tighter,
        plan_warning=plan.plan_warning,
        skipped=plan.skipped,
    )


class BudgetIn(Model):
    category_id: UUID | None = None
    amount: str = Field(max_length=32)


class OutlookItemOut(Model):
    day: date
    kind: str  # bill, move, subscription, salary or trip
    label: str
    direction: str  # "in" or "out"
    amount: MoneyOut | None  # home currency; null when no amount is set or no rate


class MonthOutlookOut(Model):
    """The ``month_outlook`` tool's figures for a compact panel; all in the home currency."""

    month: str  # YYYY-MM
    status: str  # "current", "past" or "future"
    currency: str
    received: MoneyOut
    spent: MoneyOut
    moved: MoneyOut  # main account to the user's other wallets (not cards)
    net_so_far: MoneyOut
    expected_in: MoneyOut
    expected_out: MoneyOut
    projected_net: MoneyOut
    overall: MoneyOut  # projected_net; no adjustments here
    headroom: MoneyOut  # more everyday spending that keeps overall at zero or above
    shortfall: MoneyOut  # how far below zero overall is
    items: list[OutlookItemOut]
    no_amount: list[str]  # names of expected items left out for want of an amount or a rate
    unconverted: list[MoneyOut]  # logged foreign amounts with no rate, left out


@router.get("/month-outlook")
async def month_outlook(
    auth: Auth,
    web: Runtime,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None,
) -> MonthOutlookOut:
    """Where this month (or ``month``, ``2026-10``) ends up: what came in and went out, what
    is still expected, and what that leaves. The same use case as the agent's
    ``month_outlook`` tool, without adjustments."""
    outlook = await outlook_cases.month_outlook(
        web.uow, web.rates, auth.user, now=web.clock(), month=month
    )
    return MonthOutlookOut(
        month=outlook.month.strftime("%Y-%m"),
        status=outlook.status,
        currency=outlook.currency,
        received=money(outlook.received),
        spent=money(outlook.spent),
        moved=money(outlook.moved),
        net_so_far=money(outlook.net_so_far),
        expected_in=money(outlook.expected_in),
        expected_out=money(outlook.expected_out),
        projected_net=money(outlook.projected_net),
        overall=money(outlook.overall),
        headroom=money(outlook.headroom),
        shortfall=money(outlook.shortfall),
        items=[
            OutlookItemOut(
                day=i.day,
                kind=i.kind.value,
                label=i.name,
                direction=i.direction.value,
                amount=money(i.amount) if i.amount is not None else None,
            )
            for i in outlook.items
        ],
        no_amount=outlook.no_amount,
        unconverted=[money(m) for m in outlook.unconverted],
    )


@router.put("/budgets", status_code=204)
async def set_budget(body: BudgetIn, auth: Auth, web: Runtime) -> None:
    user = auth.user
    limit = Money.of(body.amount.replace(",", ""), user.home_currency)
    await budget_cases.set_budget(web.uow(), user, body.category_id, limit, now=web.clock())


@router.delete("/budgets/{budget_id}", status_code=204)
async def remove_budget(budget_id: UUID, auth: Auth, web: Runtime) -> None:
    await budget_cases.remove_budget(web.uow(), auth.user.id, budget_id)


# --- bills ----------------------------------------------------------------------------


class BillWalletOut(Model):
    id: UUID
    name: str
    kind: str


class BillOut(Model):
    id: UUID
    name: str
    spending: bool  # marking it paid logs an expense; False for money moved, not spent
    wallet: BillWalletOut | None  # a scheduled move's destination; never set on spending
    amount: MoneyOut | None
    cadence: str
    due: date
    days_until: int
    snoozed: bool


def bill_out(view: bill_cases.BillView, now: datetime, wallets: dict[UUID, Wallet]) -> BillOut:
    bill = view.bill
    wallet = wallets.get(bill.wallet_id) if bill.wallet_id else None
    return BillOut(
        id=bill.id,
        name=bill.name,
        spending=bill.spending,
        wallet=BillWalletOut(id=wallet.id, name=wallet.name, kind=wallet.kind.value)
        if wallet
        else None,
        amount=money(bill.amount) if bill.amount else None,
        cadence=bill.cadence.value,
        due=view.due,
        days_until=view.days_until,
        snoozed=view.snoozed(now),
    )


@router.get("/bills")
async def bills(auth: Auth, web: Runtime) -> list[BillOut]:
    now = web.clock()
    wallet_names = {w.id: w for w in await wallet_cases.list_wallets(web.uow(), auth.user.id)}
    views = await bill_cases.list_bills(web.uow, auth.user, now=now)
    return [bill_out(v, now, wallet_names) for v in views]


class BillIn(Model):
    name: str = Field(min_length=1, max_length=100)
    due: date
    cadence: Literal["once", "weekly", "monthly", "yearly"] = "monthly"
    spending: bool = True
    # Makes it a scheduled move to this wallet; refused (422) on a spending bill.
    wallet_id: UUID | None = None
    amount: str | None = Field(None, max_length=32)
    currency: str | None = Field(None, max_length=3)


@router.post("/bills", status_code=201)
async def add_bill(body: BillIn, auth: Auth, web: Runtime) -> BillOut:
    user, now = auth.user, web.clock()
    amount = (
        Money.of(body.amount.replace(",", ""), body.currency or user.home_currency)
        if body.amount and body.amount.strip()
        else None
    )
    bill = await bill_cases.add_bill(
        web.uow(),
        user,
        body.name,
        body.due,
        Cadence(body.cadence),
        amount,
        now=now,
        spending=body.spending,
        wallet_id=body.wallet_id,
    )
    today = now.astimezone(_tz(user)).date()
    wallet_names = {w.id: w for w in await wallet_cases.list_wallets(web.uow(), user.id)}
    return bill_out(bill_cases.BillView(bill, body.due, None, today), now, wallet_names)


class BillPatch(Model):
    # Only the wallet can change: a wallet makes it a scheduled move, null unlinks it.
    wallet_id: UUID | None


@router.patch("/bills/{bill_id}")
async def patch_bill(bill_id: UUID, body: BillPatch, auth: Auth, web: Runtime) -> BillOut:
    user, now = auth.user, web.clock()
    bill = await bill_cases.set_bill_wallet(web.uow(), user, bill_id, body.wallet_id)
    views = await bill_cases.list_bills(web.uow, user, now=now)
    view = next(
        (v for v in views if v.bill.id == bill.id),
        bill_cases.BillView(bill, bill.anchor, None, now.astimezone(_tz(user)).date()),
    )
    wallet_names = {w.id: w for w in await wallet_cases.list_wallets(web.uow(), user.id)}
    return bill_out(view, now, wallet_names)


class BillPaidIn(Model):
    amount: str | None = Field(None, max_length=32)
    currency: str | None = Field(None, max_length=3)


class BillPaidOut(Model):
    message: str
    logged: bool  # a new expense was added for it
    moved: bool  # a scheduled move: the move to its wallet was logged now
    # spending, or a scheduled move, with no set amount and none given: nothing was logged
    needs_amount: bool


@router.post("/bills/{bill_id}/paid")
async def bill_paid(
    bill_id: UUID, auth: Auth, web: Runtime, body: BillPaidIn | None = None, due: date | None = None
) -> BillPaidOut:
    """Mark the current due date paid (done, for money moved), or the one on ``due``; a
    scheduled move logs the move to its wallet unless one like it is already there."""
    user = auth.user
    amount = (
        Money.of(body.amount.replace(",", ""), body.currency or user.home_currency)
        if body and body.amount and body.amount.strip()
        else None
    )
    paid = await bill_cases.mark_paid(
        web.uow, user, bill_id, now=web.clock(), amount=amount, due=due
    )
    bill = paid.view.bill
    return BillPaidOut(
        message=paid.message(_tz(user)),
        logged=paid.logged is not None,
        moved=paid.moved is not None,
        needs_amount=paid.amount is None and (bill.spending or bill.wallet_id is not None),
    )


@router.post("/bills/{bill_id}/snooze", status_code=204)
async def snooze_bill(bill_id: UUID, auth: Auth, web: Runtime) -> None:
    await bill_cases.snooze(web.uow, auth.user, bill_id, now=web.clock())


@router.post("/bills/{bill_id}/skip", status_code=204)
async def skip_bill(bill_id: UUID, auth: Auth, web: Runtime, due: date | None = None) -> None:
    """Say the current due date (or the one on ``due``) isn't happening: nothing is logged."""
    await bill_cases.skip(web.uow, auth.user, bill_id, now=web.clock(), due=due)


@router.delete("/bills/{bill_id}", status_code=204)
async def remove_bill(bill_id: UUID, auth: Auth, web: Runtime) -> None:
    await bill_cases.remove_bill(web.uow(), auth.user.id, bill_id, now=web.clock())


# --- salary ---------------------------------------------------------------------------


class SalaryOut(Model):
    rule: str
    day: int | None
    anchor: date | None
    description: str
    usual: MoneyOut | None
    payer: str | None
    # Earlier salaries with no name, which "fill in" could put the payer on (0 with no payer).
    unnamed_salaries: int
    next_payday: date
    days_until: int


@router.get("/salary")
async def salary(auth: Auth, web: Runtime) -> SalaryOut | None:
    view = await salary_cases.view(web.uow(), auth.user, now=web.clock())
    if view is None:
        return None
    s = view.schedule
    unnamed = await salary_cases.count_unnamed(web.uow(), auth.user) if s.payer else 0
    return SalaryOut(
        rule=s.rule.value,
        day=s.day,
        anchor=s.anchor,
        description=salary_cases.describe_rule(s),
        usual=money(s.baseline) if s.baseline else None,
        payer=s.payer,
        unnamed_salaries=unnamed,
        next_payday=view.next_payday,
        days_until=view.days_until,
    )


class SalaryIn(Model):
    rule: Literal["monthly_day", "last_weekday", "biweekly"]
    day: int | None = Field(None, ge=1, le=31)
    anchor: date | None = None
    # Who pays you. Left out keeps the saved name; null (or blank) clears it.
    payer: str | None = Field(None, max_length=MAX_PAYER)


@router.put("/salary", status_code=204)
async def set_salary_schedule(body: SalaryIn, auth: Auth, web: Runtime) -> None:
    await salary_cases.set_schedule(
        web.uow(),
        auth.user,
        PayRule(body.rule),
        day=body.day,
        anchor=body.anchor,
        payer=body.payer if "payer" in body.model_fields_set else tx_cases.UNSET,
        now=web.clock(),
    )


class NamedSalariesOut(Model):
    named: int


@router.post("/salary/name-earlier")
async def name_earlier_salaries(auth: Auth, web: Runtime) -> NamedSalariesOut:
    """The Payday page's "fill in the earlier salaries" button."""
    named = await salary_cases.name_unnamed(web.uow(), auth.user, now=web.clock())
    return NamedSalariesOut(named=named)


class UsualSalaryIn(Model):
    amount: str = Field(max_length=32)


@router.put("/salary/usual", status_code=204)
async def set_usual_salary(body: UsualSalaryIn, auth: Auth, web: Runtime) -> None:
    """Saving the form is the user's confirmation."""
    user = auth.user
    amount = Money.of(body.amount.replace(",", ""), user.home_currency)
    await salary_cases.set_baseline(web.uow(), user, amount, now=web.clock())


@router.delete("/salary", status_code=204)
async def remove_salary(auth: Auth, web: Runtime) -> None:
    await salary_cases.remove_schedule(web.uow(), auth.user.id)


# --- cash flow --------------------------------------------------------------------------


class ExpectedOut(Model):
    kind: str
    name: str
    direction: str
    amount: MoneyOut | None
    home: MoneyOut | None


class CashDayOut(Model):
    day: date
    money_in: MoneyOut
    money_out: MoneyOut
    net: MoneyOut
    expected: list[ExpectedOut]
    expected_net: MoneyOut


class CashFlowOut(Model):
    start: date
    end: date
    today: date
    currency: str
    days: list[CashDayOut]
    logged_in: MoneyOut
    logged_out: MoneyOut
    expected_in: MoneyOut
    expected_out: MoneyOut
    unknown_amounts: int
    unconverted: list[MoneyOut]


@router.get("/cashflow")
async def cashflow(
    auth: Auth,
    web: Runtime,
    month: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None,
) -> CashFlowOut:
    """One month, day by day: what was logged so far, and what's expected ahead."""
    user = auth.user
    now = web.clock()
    if month:
        try:
            first = date.fromisoformat(f"{month}-01")
        except ValueError as exc:
            raise InvalidInput("month must be a real month, like 2026-10") from exc
    else:
        first = now.astimezone(_tz(user)).date().replace(day=1)
    last = next_month_start(first) - timedelta(days=1)
    flow = await cashflow_cases.cash_flow(web.uow, web.rates, user, first, last, now=now)
    return CashFlowOut(
        start=flow.start,
        end=flow.end,
        today=flow.today,
        currency=flow.currency,
        days=[
            CashDayOut(
                day=d.day,
                money_in=money(d.money_in),
                money_out=money(d.money_out),
                net=money(d.net),
                expected=[
                    ExpectedOut(
                        kind=e.kind.value,
                        name=e.name,
                        direction=e.direction.value,
                        amount=money(e.amount) if e.amount else None,
                        home=money(e.home) if e.home else None,
                    )
                    for e in d.expected
                ],
                expected_net=money(d.expected_net),
            )
            for d in flow.days
        ],
        logged_in=money(flow.logged_in),
        logged_out=money(flow.logged_out),
        expected_in=money(flow.expected_in),
        expected_out=money(flow.expected_out),
        unknown_amounts=flow.unknown_amounts,
        unconverted=[money(m) for m in flow.unconverted],
    )


# --- subscriptions ----------------------------------------------------------------------


class SubscriptionOut(Model):
    id: UUID
    name: str
    cadence: str
    amount: MoneyOut
    monthly: MoneyOut
    last_charged_on: date
    next_charge: date
    previous_amount: MoneyOut | None
    price_changed_on: date | None


class SubscriptionsOut(Model):
    tracked: list[SubscriptionOut]
    proposed: list[SubscriptionOut]
    monthly_totals: list[MoneyOut]


def _subscription_out(view: subscription_cases.SubscriptionView) -> SubscriptionOut:
    s = view.subscription
    return SubscriptionOut(
        id=s.id,
        name=s.name,
        cadence=s.cadence.value,
        amount=money(s.amount),
        monthly=money(view.monthly),
        last_charged_on=s.last_charged_on,
        next_charge=view.next_charge,
        previous_amount=money(s.previous_amount) if s.previous_amount else None,
        price_changed_on=s.price_changed_on,
    )


@router.get("/subscriptions")
async def subscriptions(auth: Auth, web: Runtime) -> SubscriptionsOut:
    found = await subscription_cases.overview(web.uow(), auth.user.id)
    return SubscriptionsOut(
        tracked=[_subscription_out(v) for v in found.tracked],
        proposed=[_subscription_out(v) for v in found.proposed],
        monthly_totals=[money(m) for m in found.monthly_totals],
    )


@router.post("/subscriptions/{subscription_id}/track", status_code=204)
async def track_subscription(subscription_id: UUID, auth: Auth, web: Runtime) -> None:
    await subscription_cases.track(web.uow(), auth.user.id, subscription_id, now=web.clock())


@router.post("/subscriptions/{subscription_id}/dismiss", status_code=204)
async def dismiss_subscription(subscription_id: UUID, auth: Auth, web: Runtime) -> None:
    """Turn down a proposal, or stop tracking one. It isn't proposed again."""
    await subscription_cases.dismiss(web.uow(), auth.user.id, subscription_id, now=web.clock())


# --- transaction updates on Telegram ----------------------------------------------------


class UpdatesOut(Model):
    frequency: Frequency
    daily_at: str  # HH:MM, the daily summary's time
    description: str
    options: dict[Frequency, str]
    quiet_start: str  # HH:MM, local time; the same as quiet_end means no quiet hours
    quiet_end: str
    move_alert_percent: Decimal  # a stock moving this much in a day is a big move: 1 to 20
    market_summary: bool  # the morning summary of the US market
    daily_cap: int  # messages a day before the rest wait for a digest: 3 to 20


def _updates_out(settings: NotificationSettings) -> UpdatesOut:
    return UpdatesOut(
        frequency=settings.frequency,
        daily_at=settings.daily_at.strftime("%H:%M"),
        description=notify_cases.describe(settings),
        options={f: label(f, settings.daily_at) for f in Frequency},
        quiet_start=settings.quiet_start.strftime("%H:%M"),
        quiet_end=settings.quiet_end.strftime("%H:%M"),
        move_alert_percent=settings.move_alert_percent,
        market_summary=settings.market_summary,
        daily_cap=settings.daily_cap,
    )


@router.get("/notifications")
async def notifications(auth: Auth, web: Runtime) -> UpdatesOut:
    return _updates_out(await notify_cases.get_settings(web.uow(), auth.user.id))


class UpdatesIn(Model):
    """What to change; what is left out stays as it was."""

    frequency: Frequency | None = None
    daily_at: time | None = None  # only with daily
    quiet_start: time | None = None
    quiet_end: time | None = None
    move_alert_percent: Decimal | None = None  # 1 to 20
    market_summary: bool | None = None
    daily_cap: int | None = None  # 3 to 20


@router.put("/notifications")
async def set_notifications(body: UpdatesIn, auth: Auth, web: Runtime) -> UpdatesOut:
    now = web.clock()
    updated = await notify_cases.get_settings(web.uow(), auth.user.id)
    if body.frequency is not None or body.daily_at is not None:
        updated = await notify_cases.set_frequency(
            web.uow(),
            auth.user.id,
            body.frequency or updated.frequency,
            now=now,
            daily_at=body.daily_at,
        )
    if any(
        v is not None
        for v in (
            body.quiet_start,
            body.quiet_end,
            body.move_alert_percent,
            body.market_summary,
            body.daily_cap,
        )
    ):
        updated = await notify_cases.set_market(
            web.uow(),
            auth.user.id,
            now=now,
            move_alert_percent=body.move_alert_percent,
            market_summary=body.market_summary,
            quiet_start=body.quiet_start,
            quiet_end=body.quiet_end,
            daily_cap=body.daily_cap,
        )
    return _updates_out(updated)


# --- how Nexus talks ----------------------------------------------------------------------


class VoicePresetOut(Model):
    id: str
    label: str
    blurb: str
    emoji: str  # the dials this preset starts with
    length: str
    humour: str


class VoiceOut(Model):
    preset: str
    emoji: str
    length: str
    humour: str
    note: str | None
    presets: list[VoicePresetOut]


def _voice_out(voice: VoiceSettings) -> VoiceOut:
    return VoiceOut(
        preset=voice.preset,
        emoji=voice.emoji,
        length=voice.length,
        humour=voice.humour,
        note=voice.note,
        presets=[
            VoicePresetOut(
                id=p.id, label=p.label, blurb=p.blurb, emoji=p.emoji, length=p.length,
                humour=p.humour,
            )
            for p in PRESETS
        ],
    )  # fmt: skip


@router.get("/settings/voice")
async def get_voice(auth: Auth, web: Runtime) -> VoiceOut:
    return _voice_out(await voice_cases.get_voice(web.uow(), auth.user.id))


class VoiceIn(Model):
    """What to change; what is left out stays as it was. A preset starts from its
    own emoji, length and humour unless those are given too. A note of "" or null clears it."""

    preset: str | None = None
    emoji: str | None = None
    length: str | None = None
    humour: str | None = None
    note: str | None = None


@router.put("/settings/voice")
async def set_voice(body: VoiceIn, auth: Auth, web: Runtime) -> VoiceOut:
    updated = await voice_cases.set_voice(
        web.uow(),
        auth.user.id,
        preset=body.preset,
        emoji=body.emoji,
        length=body.length,
        humour=body.humour,
        note=body.note,
        clear_note="note" in body.model_fields_set and body.note is None,
        now=web.clock(),
    )
    return _voice_out(updated)


class PreferencesIn(Model):
    track_cards: bool | None = None
    show_invest: bool | None = None
    show_travel: bool | None = None

    @model_validator(mode="after")
    def _only_what_is_sent(self) -> Self:
        """Send at least one, and not as null: only the fields sent are changed."""
        sent = self.model_fields_set
        if not sent or any(getattr(self, name) is None for name in sent):
            raise ValueError("send at least one preference, each true or false")
        return self


@router.put("/settings/preferences")
async def set_preferences(body: PreferencesIn, auth: Auth, web: Runtime) -> PreferencesOut:
    """Change the preferences sent (only those). ``track_cards``: whether to keep track of
    which card paid; off, the usual card isn't applied to new expenses, emails and imports
    don't name a card, and the assistant doesn't ask; what is stored stays, and turning it on
    again brings it back. ``show_invest`` and ``show_travel``: whether Invest and Travel show
    in the menu (the pages and chat work either way); setting one, either way, is the user's
    choice, so a false is never turned on by itself. Allowed for a demo. Returns them all."""
    user = await user_cases.set_preferences(
        web.uow(),
        auth.user.id,
        track_cards=body.track_cards,
        show_invest=body.show_invest,
        show_travel=body.show_travel,
    )
    return preferences_out(user)


class NotificationOut(Model):
    id: UUID
    kind: str
    level: Level
    text: str
    link: str | None  # a web path that opens what it is about
    status: Status
    created_at: datetime
    sent_at: datetime | None  # when it went, alone or in a digest
    held_until: datetime | None


@router.get("/notifications/history")
async def notification_history(auth: Auth, web: Runtime) -> list[NotificationOut]:
    """What Nexus meant to tell the user on Telegram in the last 30 days, newest first."""
    found = await message_cases.history(web.uow(), auth.user.id, now=web.clock())
    return [
        NotificationOut(
            id=n.id,
            kind=n.kind,
            level=n.level,
            text=n.text,
            link=n.link,
            status=n.status,
            created_at=n.created_at,
            sent_at=n.sent_at,
            held_until=n.held_until,
        )
        for n in found
    ]


# --- Telegram message when someone changes a trip the user shares ---------------------


class TripAlertsOut(Model):
    enabled: bool  # on by default


@router.get("/trip-alerts")
async def trip_alerts(auth: Auth, web: Runtime) -> TripAlertsOut:
    return TripAlertsOut(enabled=auth.user.trip_activity_alerts)


class TripAlertsIn(Model):
    enabled: bool


@router.put("/trip-alerts")
async def set_trip_alerts(body: TripAlertsIn, auth: Auth, web: Runtime) -> TripAlertsOut:
    """Whether the user is told on Telegram when someone else changes a trip they share
    (one message per trip every 30 minutes at most)."""
    async with web.uow() as uow:
        await uow.ledger.set_trip_activity_alerts(auth.user.id, body.enabled)
        await uow.commit()
    return TripAlertsOut(enabled=body.enabled)


# --- departments and their runs --------------------------------------------------------


class DepartmentOut(Model):
    name: str
    label: str
    emoji: str
    blurb: str


@router.get("/departments")
async def list_departments(auth: Auth, web: Runtime) -> list[DepartmentOut]:
    """The teams behind the front desk, for the web app's switcher."""
    return [
        DepartmentOut(name=d.name, label=d.label, emoji=d.emoji, blurb=d.blurb)
        for d in web.departments.departments.values()
    ]


class FeedActionOut(Model):
    key: str
    label: str
    method: str
    path: str  # relative to /api
    body: dict[str, Any] | None = None  # the JSON to send with it, when the endpoint takes one


class FeedItemOut(Model):
    department: str
    kind: str
    text: str
    link: str
    urgent: bool
    # How soon it needs the user, and the list's order: "now" (urgent), "today" (about
    # something today) or "soon" (the rest). The list comes sorted by it.
    when: str
    actions: list[FeedActionOut]  # buttons that settle the item; usually none


@router.get("/home")
async def home(auth: Auth, web: Runtime) -> list[FeedItemOut]:
    """The front desk's "needs you" list across departments."""
    items = await home_cases.needs_you(web.uow, web.rates, auth.user, now=web.clock())
    return [
        FeedItemOut(
            department=i.department,
            kind=i.kind,
            text=i.text,
            link=i.link,
            urgent=i.urgent,
            when=i.when,
            actions=[
                FeedActionOut(key=a.key, label=a.label, method=a.method, path=a.path, body=a.body)
                for a in i.actions
            ],
        )
        for i in items
    ]


class SetupItemOut(Model):
    key: str
    label: str
    done: bool
    link: str  # the web page where it is done
    ask: str  # a sentence the web can send to the chat to do it there


class SetupOut(Model):
    dismissed: bool
    items: list[SetupItemOut]


@router.get("/setup")
async def setup(auth: Auth, web: Runtime) -> SetupOut:
    """Home's setup checklist: what is already set up and what isn't."""
    found = await setup_cases.checklist(web.uow(), auth.user)
    return SetupOut(
        dismissed=found.dismissed,
        items=[
            SetupItemOut(key=i.key, label=i.label, done=i.done, link=i.link, ask=i.ask)
            for i in found.items
        ],
    )


@router.post("/setup/dismiss", status_code=204)
async def dismiss_setup(auth: Auth, web: Runtime) -> None:
    """Put the checklist away. Safe to repeat."""
    await setup_cases.dismiss(web.uow(), auth.user, now=web.clock())


class RunOut(Model):
    id: UUID
    department: str
    kind: str
    title: str
    status: str
    progress: str
    steps_done: int
    steps_total: int
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    finished_at: datetime | None


def _run_out(run: Run) -> RunOut:
    return RunOut(
        id=run.id,
        department=run.department,
        kind=run.kind,
        title=run.title,
        status=run.status.value,
        progress=run.progress,
        steps_done=run.steps_done,
        steps_total=run.steps_total,
        result=run.result,
        error=run.error,
        created_at=run.created_at,
        finished_at=run.finished_at,
    )


@router.get("/runs")
async def list_runs(auth: Auth, web: Runtime) -> list[RunOut]:
    """Department jobs going now, then the last week's finished ones."""
    runs = await department_cases.list_runs(web.uow(), auth.user.id, now=web.clock())
    return [_run_out(r) for r in runs]


@router.get("/runs/{run_id}")
async def get_run(run_id: UUID, auth: Auth, web: Runtime) -> RunOut:
    return _run_out(await department_cases.get_run(web.uow(), auth.user.id, run_id))


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: UUID, auth: Auth, web: Runtime) -> RunOut:
    run = await department_cases.cancel_run(web.uow(), auth.user.id, run_id, now=web.clock())
    return _run_out(run)


# --- chat -----------------------------------------------------------------------------


class ChatIn(Model):
    message: str = Field(min_length=1, max_length=2000)


class ChatLineOut(Model):
    id: int
    role: str  # "user" or "nexus"
    text: str
    channel: str | None
    at: datetime


class ChatHistoryOut(Model):
    lines: list[ChatLineOut]  # oldest first
    more: bool  # older lines exist (ask again with before=the first line's id)
    pending: ReplyOut | None  # a confirmation still waiting, with its buttons


@router.get("/chat/history")
async def chat_history(
    auth: Auth,
    web: Runtime,
    before: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
) -> ChatHistoryOut:
    """The running chat as the user saw it, on the web or Telegram; notifications
    aren't part of it."""
    async with web.uow() as tx:
        found = await tx.memory.chat(auth.user.id, limit + 1, before)
    more = len(found) > limit
    lines = found[-limit:]
    pending = await web.service.chat_pending(auth.user.id) if before is None else None
    return ChatHistoryOut(
        lines=[
            ChatLineOut(
                id=x.id or 0, role=x.role.value, text=x.text, channel=x.channel, at=x.created_at
            )
            for x in lines
        ],
        more=more,
        pending=replies_out([pending])[0] if pending else None,
    )


@router.post("/chat")
async def chat(body: ChatIn, auth: Auth, web: Runtime) -> list[ReplyOut]:
    ref = f"web:{auth.session.token_hash[:16]}:{web.clock().timestamp()}"
    return replies_out(await web.service.handle_text(auth.user.id, body.message, ref))


@router.post("/chat/stream")
async def chat_stream(body: ChatIn, auth: Auth, web: Runtime) -> StreamingResponse:
    """The same turn as ``POST /chat``, as a ``text/event-stream``: ``step`` events while
    it works, then ``replies`` (what ``/chat`` returns) or ``error``. Same sign-in, origin,
    CSRF and limits. A browser that leaves doesn't cancel the turn."""
    ref = f"web:{auth.session.token_hash[:16]}:{web.clock().timestamp()}"
    return stream_turn(
        web.service,
        auth.user.id,
        body.message,
        ref,
        replies=lambda done: [r.model_dump(mode="json") for r in replies_out(done)],
        views=web.settings.panels_enabled,
    )


@router.post("/chat/stop", status_code=204)
async def chat_stop(auth: Auth, web: Runtime) -> None:
    """Ask for the running chat turn to end at its next step, saying what it already did.
    Nothing is interrupted mid-write; with no turn running it does nothing."""
    web.service.request_stop(auth.user.id)


# A multipart body adds a little to the recording itself.
_VOICE_OVERHEAD = 64 * 1024


async def _recording(request: Request, web: WebRuntime) -> tuple[bytes, str]:
    """The recording of a request (multipart, field ``audio``) and its type, for a voice
    note or a spoken turn: 503 when voice isn't set up, 413 over 5 MB (by the declared
    size before the body is read, then by what arrived), 415 for a type browsers don't
    record, 422 when it isn't sent as the field ``audio``. The one place these rules live."""
    if not web.service.hears_voice:
        raise HTTPException(status_code=503, detail=speech_rules.NOT_SET_UP)
    too_long = HTTPException(status_code=413, detail=speech_rules.TOO_LONG)
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > speech_rules.MAX_BYTES + _VOICE_OVERHEAD:
        raise too_long
    try:
        form = await request.form(max_files=1, max_fields=1)
    except Exception as exc:  # not multipart, or malformed
        raise HTTPException(
            status_code=422, detail="send the recording as form field audio"
        ) from exc
    upload = form.get("audio")
    if not isinstance(upload, UploadFile):
        raise HTTPException(status_code=422, detail="send the recording as form field audio")
    mime = speech_rules.base_type(upload.content_type or "")
    if mime not in speech_rules.WEB_TYPES:
        raise HTTPException(status_code=415, detail=speech_rules.UNSUPPORTED)
    audio = await upload.read(speech_rules.MAX_BYTES + 1)
    await form.close()
    if len(audio) > speech_rules.MAX_BYTES:
        raise too_long
    return audio, mime


@router.post("/chat/voice")
async def chat_voice(request: Request, auth: Auth, web: Runtime) -> list[ReplyOut]:
    """A voice note (multipart, field ``audio``), handled as if its words were typed.
    413 over 5 MB, 415 for a type browsers don't record, 429 past 30 an hour, 503 when
    voice notes aren't set up. Nothing is kept of the recording."""
    audio, mime = await _recording(request, web)
    ref = f"web:{auth.session.token_hash[:16]}:{web.clock().timestamp()}"
    return replies_out(await web.service.handle_voice(auth.user.id, audio, mime, ref))


@router.post("/chat/talk")
async def chat_talk(request: Request, auth: Auth, web: Runtime) -> StreamingResponse:
    """A spoken turn in one request: a recording (multipart, field ``audio``) answered as
    ``POST /chat/stream`` answers, with a ``heard`` frame first (the transcript). The same
    size, type, rate and demo rules as ``/chat/voice``, so the same 413, 415, 429 and 503,
    before the stream opens. A recording that gives no words ends the stream with
    ``error`` and runs no turn. The turn is shaped for the ear and kept in the chat as a
    voice note's words are. Nothing is kept or logged of the recording or what it said."""
    audio, mime = await _recording(request, web)
    ref = f"web:{auth.session.token_hash[:16]}:{web.clock().timestamp()}"
    heard = await web.service.hear_voice(auth.user.id, audio, mime)
    if isinstance(heard, Reply):
        return stream_refusal(heard.text)
    return stream_talk(
        web.service,
        auth.user.id,
        heard,
        ref,
        replies=lambda done: [r.model_dump(mode="json") for r in replies_out(done)],
        views=web.settings.panels_enabled,
    )


class SpeechIn(Model):
    text: str = Field(min_length=1, max_length=speaking_cases.MAX_CHARACTERS)


SPEECH_OFF = "Spoken replies aren't set up."
SPEECH_FAILED = "Couldn't speak that just now. The reply is still on screen."


@router.post("/speech")
async def speech(body: SpeechIn, auth: Auth, web: Runtime) -> Response:
    """A sentence of one of Nexus's recent replies, spoken: the audio as it is
    (``audio/mpeg`` or ``audio/wav``), never cached. 422 over 400 characters, 403 for text
    Nexus didn't say lately, 429 past the user's characters for the day (or too many at
    once), 503 when spoken replies aren't set up, 502 when no speech model answered. The
    text and audio are never logged or kept."""
    if web.speaker is None:
        raise HTTPException(status_code=503, detail=SPEECH_OFF)
    limit(web, auth, "speech")
    await demo_use(web, auth)  # all demos' daily spend cap; demos' characters are capped below
    settings = web.settings
    cap = settings.tts_demo_daily_characters if auth.user.is_demo else settings.tts_daily_characters
    try:
        spoken = await speaking_cases.speak_reply(
            web.uow, web.speaker, auth.user, body.text, now=web.clock(), daily_cap=cap
        )
    except SpeakError as exc:
        raise HTTPException(status_code=502, detail=SPEECH_FAILED) from exc
    return Response(
        content=spoken.audio,
        media_type=spoken.media_type,
        headers={"Cache-Control": "no-store"},
    )


class PressIn(Model):
    data: str = Field(min_length=1, max_length=64)


@router.post("/chat/press")
async def press(body: PressIn, auth: Auth, web: Runtime) -> list[ReplyOut]:
    """Confirm/Cancel, Undo and quick-action buttons, as on Telegram."""
    return replies_out(await web.service.press(auth.user.id, body.data))
