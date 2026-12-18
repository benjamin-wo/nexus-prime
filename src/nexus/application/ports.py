"""What the use cases need from storage. Implemented in ``nexus.infra.db``.

Every method is scoped to one user. Implementations must filter on
``user_id`` in the query itself, never after loading.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from types import TracebackType
from typing import Any, Protocol, Self
from uuid import UUID

from nexus.application.fx import Rate
from nexus.domain.access import Invite, Session
from nexus.domain.alerts import AlertKind, MarketAlert
from nexus.domain.bookings import Booking, BookingDraft
from nexus.domain.chat import ChatLine
from nexus.domain.coach import TrainingProfile, WorkoutSuggestion
from nexus.domain.departments import Run, Usage
from nexus.domain.destination_photos import DestinationPhoto
from nexus.domain.email import EmailConnection, ExpenseDraft, FetchedEmail, InboundEmail, Screening
from nexus.domain.gym import Equipment, Exercise, Level, Muscle
from nexus.domain.gym_training import Routine, SetEntry, TrainingPlan, WeightUnit, Workout
from nexus.domain.health import ConsentScope, HealthProfile, Sample, SampleKind
from nexus.domain.identity import Identity, Provider
from nexus.domain.investments import (
    Dividend,
    DraftStatus,
    Holding,
    HoldingsDraft,
    Position,
    Trade,
)
from nexus.domain.ledger import (
    Category,
    Direction,
    Lineage,
    MenuSection,
    OpenIou,
    Revision,
    RevisionKind,
    Settlement,
    Source,
    Split,
    Transaction,
    TransactionStatus,
    User,
    UserId,
    Wallet,
    ZoneSource,
)
from nexus.domain.market import Bar, Quote
from nexus.domain.memory import Memory, MemoryKind, Subject
from nexus.domain.money import Money
from nexus.domain.news import EarningsDate, NewsItem
from nexus.domain.notifications import Notification, NotificationSettings, Status
from nexus.domain.nutrition import Food, MealEntry, UserFood
from nexus.domain.packing import PackItem
from nexus.domain.planning import Bill, BillOccurrence, Budget, BudgetOverride, SalarySchedule
from nexus.domain.plans import Followed, SavedPlan
from nexus.domain.prep import Cover, Todo
from nexus.domain.receipts import Receipt
from nexus.domain.recurring import Subscription
from nexus.domain.rules import CategoryRule
from nexus.domain.settle import PaidByOther
from nexus.domain.split_habits import SplitHabit
from nexus.domain.statements import SavedMapping, StatementImport
from nexus.domain.trip_access import Activity, DigestState, TripAccess, TripInvite, TripMember
from nexus.domain.trip_changes import TripChange
from nexus.domain.trips import RateWatch, Share, Stop, Trip
from nexus.domain.voice import VoiceSettings


class SortField(StrEnum):
    OCCURRED_AT = "occurred_at"
    AMOUNT = "amount"


@dataclass(frozen=True, slots=True)
class LedgerQuery:
    direction: Direction | None = None
    start: datetime | None = None  # inclusive
    end: datetime | None = None  # exclusive
    category_id: UUID | None = None
    uncategorized: bool = False
    source: Source | None = None
    status: TransactionStatus | None = None
    search: str | None = None
    # Moves only: those into or out of this wallet, out of this one, into this one.
    wallet_id: UUID | None = None
    from_wallet_id: UUID | None = None
    to_wallet_id: UUID | None = None
    # Money out only: paid with this wallet, or with none (``without_paid_with``).
    paid_with_wallet_id: UUID | None = None
    without_paid_with: bool = False
    include_deleted: bool = False
    only_deleted: bool = False
    sort: SortField = SortField.OCCURRED_AT
    descending: bool = True
    limit: int = 50
    offset: int = 0


@dataclass(frozen=True, slots=True)
class Page:
    items: list[Transaction]
    total: int


@dataclass(frozen=True, slots=True)
class DirectionTotal:
    direction: Direction
    total: Money
    count: int


@dataclass(frozen=True, slots=True)
class DayTotal:
    """Confirmed totals for one direction, category, currency and local day."""

    direction: Direction
    category_id: UUID | None
    category_name: str | None
    day: date
    total: Money
    count: int


@dataclass(frozen=True, slots=True)
class MoveTotal:
    """Confirmed moves between two wallets in one currency on one local day: the amounts
    that left the first wallet."""

    from_wallet_id: UUID
    to_wallet_id: UUID
    day: date
    total: Money
    count: int


@dataclass(frozen=True, slots=True)
class CategoryTotal:
    category_id: UUID | None
    category_name: str | None
    total: Money
    count: int


class LedgerRepository(Protocol):
    # users
    async def insert_user_if_absent(self, user: User) -> bool: ...
    async def get_user_by_telegram_id(self, telegram_user_id: int) -> User | None: ...
    async def get_user_by_identity(self, provider: Provider, subject: str) -> User | None: ...
    async def add_identity(
        self, user_id: UserId, provider: Provider, subject: str, email: str | None = None
    ) -> Identity: ...
    async def list_identities(self, user_id: UserId) -> list[Identity]: ...
    async def get_user(self, user_id: UserId, *, for_update: bool = False) -> User | None: ...
    async def set_timezone(
        self, user_id: UserId, timezone: str, source: ZoneSource, set_at: datetime | None
    ) -> None:
        """Save the user's current time zone, what set it and when they last said so."""
        ...

    async def users_with_zone_source(self, source: ZoneSource) -> list[UserId]: ...
    async def expired_demo_users(self, now: datetime, *, limit: int) -> list[User]: ...
    async def record_demo_start(self, day: date) -> None: ...
    async def set_display_name(self, user_id: UserId, name: str) -> None: ...
    async def set_trip_activity_alerts(self, user_id: UserId, on: bool) -> None: ...
    async def set_setup_dismissed(self, user_id: UserId, at: datetime | None) -> None:
        """Put away Home's setup checklist (``at``), or bring it back (None)."""
        ...

    async def set_track_cards(self, user_id: UserId, on: bool) -> None:
        """Whether the user keeps track of which card paid (off: simple mode)."""
        ...

    async def set_menu(
        self,
        user_id: UserId,
        *,
        invest: bool | None = None,
        travel: bool | None = None,
        health: bool | None = None,
    ) -> None:
        """The user's own choice of which sections show in the menu; a section left None is
        not changed. A False sticks: nothing turns it on by itself afterwards."""
        ...

    async def turn_on_menu(self, user_id: UserId, section: MenuSection) -> bool:
        """Show a section in the menu if the user has not decided (null). True if it was
        turned on now; False when it was already shown or the user turned it off."""
        ...

    async def set_card_tracking_asked(self, user_id: UserId) -> None:
        """They have been asked about tracking which card paid, or chose it themselves: never
        ask again."""
        ...

    async def set_usual_card(self, user_id: UserId, wallet_id: UUID | None) -> None:
        """The wallet new expenses are paid with when none is said; None for no usual card.
        The caller has checked it is the user's own, and can pay."""
        ...

    # categories
    async def insert_category(self, category: Category) -> None: ...
    async def get_category(self, user_id: UserId, category_id: UUID) -> Category | None: ...
    async def list_categories(self, user_id: UserId) -> list[Category]: ...
    async def update_category(self, category: Category) -> None: ...
    async def merge_category(
        self, user_id: UserId, source_id: UUID, target_id: UUID, now: datetime, *, keep_budget: bool
    ) -> int:
        """Move the source's transactions and rules to the target, then delete the source
        and any budget still on it. With keep_budget, the source's budget moves to the
        target first if the target has none. Returns how many transactions moved."""
        ...

    # wallets
    async def insert_wallet(self, wallet: Wallet) -> None:
        """Raises Conflict if the user has a wallet with that name (any case), or a second
        main account."""
        ...

    async def get_wallet(self, user_id: UserId, wallet_id: UUID) -> Wallet | None: ...
    async def spending_wallet(self, user_id: UserId) -> Wallet | None: ...
    async def list_wallets(self, user_id: UserId) -> list[Wallet]:
        """The main account first, then by name."""
        ...

    async def update_wallet(self, wallet: Wallet) -> None:
        """Name, kind, match words and card details. Raises Conflict like insert_wallet."""
        ...

    async def count_moves(self, user_id: UserId, wallet_id: UUID) -> int:
        """Moves into or out of this wallet, deleted ones too (they still name it)."""
        ...

    async def repoint_moves(
        self, user_id: UserId, old_id: UUID, new_id: UUID, now: datetime
    ) -> tuple[int, int]:
        """Make every move that names ``old_id`` name ``new_id`` instead. A move between
        the two would end up from a wallet to itself, so it is removed outright (a deleted
        row would still name the old wallet), with its history. Returns (moves repointed,
        moves removed)."""
        ...

    async def delete_wallet(self, user_id: UserId, wallet_id: UUID) -> None:
        """Only once no move names it (see repoint_moves)."""
        ...

    # receipts
    async def insert_receipt(self, receipt: Receipt) -> None: ...
    async def attach_receipt(
        self, user_id: UserId, receipt_id: UUID, transaction_id: UUID, *, stashed_after: datetime
    ) -> bool: ...
    async def live_receipt(self, user_id: UserId, transaction_id: UUID) -> Receipt | None: ...
    async def transactions_with_receipts(
        self, user_id: UserId, transaction_ids: list[UUID]
    ) -> set[UUID]: ...
    async def receipts_to_purge(self, now: datetime, limit: int) -> list[Receipt]:
        """Across all users: for the purge job only."""
        ...

    async def delete_receipt(self, user_id: UserId, receipt_id: UUID) -> None: ...

    # category rules
    async def insert_category_rule(self, rule: CategoryRule) -> None:
        """Raises Conflict if an active rule already has this pattern."""
        ...

    async def update_category_rule(self, rule: CategoryRule) -> None: ...
    async def get_category_rule(self, user_id: UserId, rule_id: UUID) -> CategoryRule | None:
        """Archived rules too, so old transactions can still explain themselves."""
        ...

    async def list_category_rules(self, user_id: UserId) -> list[CategoryRule]:
        """Active rules only."""
        ...

    # transactions
    async def insert_transaction(self, tx: Transaction) -> None: ...
    async def insert_transaction_once(self, tx: Transaction) -> bool:
        """Insert a transaction that has a ``client_ref``; False (and nothing written) when the
        user already has one with that key, even if another request is committing it now."""
        ...

    async def transaction_by_client_ref(
        self, user_id: UserId, client_ref: str
    ) -> Transaction | None:
        """The user's transaction with this client key, deleted or not."""
        ...

    async def get_transaction(
        self, user_id: UserId, transaction_id: UUID, *, for_update: bool = False
    ) -> Transaction | None: ...
    async def update_transaction(self, tx: Transaction) -> None: ...
    async def recent_with_counterparty(
        self, user_id: UserId, direction: Direction, since: datetime, *, limit: int
    ) -> list[Transaction]: ...
    async def count_unnamed_salaries(self, user_id: UserId) -> int:
        """Salary rows (money in, noted "Salary" or logged by a payday check-in) with no
        counterparty."""
        ...

    async def name_unnamed_salaries(self, user_id: UserId, name: str, at: datetime) -> int:
        """Set the counterparty on exactly those rows; returns how many."""
        ...

    async def list_transactions(self, user_id: UserId, query: LedgerQuery) -> Page: ...
    async def outgoing_since(
        self, user_id: UserId, start: datetime, *, limit: int
    ) -> list[Transaction]:
        """Live expenses with a merchant, since ``start``, newest first."""
        ...

    async def logged_between(
        self, user_id: UserId, start: datetime, end: datetime, *, limit: int
    ) -> list[Transaction]:
        """Live transactions created (not occurred) in [start, end), oldest first."""
        ...

    # Totals count the user's own money: with ``net``, what friends paid back
    # comes off the bill it repaid, and isn't counted as money in. Without it, the
    # amounts as they left and reached the account (cash flow).
    async def totals_by_direction(
        self, user_id: UserId, start: datetime, end: datetime, *, net: bool = True
    ) -> list[DirectionTotal]: ...
    async def totals_by_day(
        self, user_id: UserId, start: datetime, end: datetime, timezone: str, *, net: bool = True
    ) -> list[DayTotal]: ...
    async def spending_by_category(
        self, user_id: UserId, start: datetime, end: datetime, *, net: bool = True
    ) -> list[CategoryTotal]: ...
    async def paid_with_by_day(
        self, user_id: UserId, wallet_id: UUID, start: datetime, end: datetime, timezone: str
    ) -> list[DayTotal]:
        """Confirmed, live money out paid with this wallet in [start, end), as it left
        (friends' repayments not taken off), per currency and local day. No category."""
        ...

    async def moves_by_day(
        self, user_id: UserId, start: datetime, end: datetime, timezone: str
    ) -> list[MoveTotal]:
        """Confirmed, live moves in [start, end) per wallet pair, currency and local day."""
        ...

    # external sources (also the "never re-import" tombstones)
    async def claim_source(
        self, user_id: UserId, source: Source, external_id: str, transaction_id: UUID | None
    ) -> None: ...
    async def source_claimed(self, user_id: UserId, source: Source, external_id: str) -> bool: ...

    # revisions
    async def insert_revision(
        self,
        user_id: UserId,
        transaction_id: UUID,
        kind: RevisionKind,
        before: dict[str, Any] | None,
        created_at: datetime,
    ) -> None: ...
    async def latest_open_revision(self, user_id: UserId) -> Revision | None: ...
    async def mark_undone(self, user_id: UserId, revision_id: int, at: datetime) -> None: ...

    # splits and settlements
    async def list_splits(self, user_id: UserId, transaction_id: UUID) -> list[Split]: ...
    async def has_settlements(self, user_id: UserId, transaction_id: UUID) -> bool: ...
    async def lineage(self, user_id: UserId, transaction_ids: list[UUID]) -> dict[UUID, Lineage]:
        """For each of these transactions that was split or repaid something: its
        shares and the repayments that link it to other transactions."""
        ...

    async def has_settlements_for_income(self, user_id: UserId, income_id: UUID) -> bool:
        """Whether this money in paid off any IOU."""
        ...

    # possible duplicates
    async def dismissed_pairs(self, user_id: UserId, ids: list[UUID]) -> set[tuple[str, str]]:
        """Pairs (as duplicates.pair_key) the user said aren't one payment, among
        any that include one of these transactions."""
        ...

    async def dismiss_pair(self, user_id: UserId, pair: tuple[str, str], at: datetime) -> None: ...

    async def replace_splits(
        self, user_id: UserId, transaction_id: UUID, splits: list[Split]
    ) -> None: ...

    # splitting habits
    async def list_split_habits(self, user_id: UserId) -> list[SplitHabit]: ...
    async def upsert_split_habit(
        self, user_id: UserId, person: str, applies_to: str | None, share: Decimal, at: datetime
    ) -> SplitHabit:
        """Saves the habit for this person (any case) and category (None: any); one that
        exists is changed to this share, and keeps its place."""
        ...

    async def delete_split_habits(self, user_id: UserId, habit_ids: list[UUID]) -> int: ...
    async def move_split_habits(
        self, user_id: UserId, habit_ids: list[UUID], applies_to: str
    ) -> int:
        """Points these habits at another category name. The caller has made sure none lands
        beside a habit for the same person on that name."""
        ...

    async def split_people(self, user_id: UserId, limit: int) -> list[tuple[str, datetime]]:
        """People the user has split with, in a split or a habit, each spelling once, with
        when they were last used; newest first."""
        ...

    async def open_ious(
        self, user_id: UserId, *, participant_name: str | None = None, for_update: bool = False
    ) -> list[OpenIou]: ...
    async def insert_settlements(self, settlements: list[Settlement]) -> None: ...

    # web access
    async def grant_web_access(self, user_id: UserId, at: datetime) -> None: ...
    async def insert_invite(self, invite: Invite) -> None: ...
    async def get_invite(self, token_hash: str, *, for_update: bool = False) -> Invite | None: ...
    async def redeem_invite(self, invite_id: UUID, user_id: UserId, at: datetime) -> None: ...
    async def insert_session(self, session: Session) -> None: ...
    async def get_session(self, token_hash: str) -> Session | None: ...
    async def revoke_session(self, token_hash: str, at: datetime) -> None: ...
    async def renew_session(self, token_hash: str, *, seen: datetime, until: datetime) -> bool: ...
    async def insert_login_link(
        self, user_id: UserId, token_hash: str, *, now: datetime, expires_at: datetime
    ) -> None: ...
    async def use_login_link(self, token_hash: str, now: datetime) -> UserId | None: ...

    # channel bookkeeping
    async def claim_inbound_event(self, channel: str, event_id: str) -> bool:
        """True the first time an event is seen; False for a redelivery."""
        ...

    async def insert_capability_gap(
        self, user_id: UserId, request: str, intent: str, channel: str
    ) -> None: ...


class PlanningRepository(Protocol):
    """Budgets and their alerts. Scoped to one user like the ledger."""

    async def upsert_budget(self, budget: Budget) -> Budget:
        """Insert, or replace the limit of the user's budget for the same category
        (or the overall one). Returns the stored budget."""
        ...

    async def list_budgets(self, user_id: UserId) -> list[Budget]: ...
    async def get_budget(self, user_id: UserId, budget_id: UUID) -> Budget | None: ...
    async def delete_budget(self, user_id: UserId, budget_id: UUID) -> bool: ...
    async def users_with_budgets(self) -> list[UserId]: ...
    async def upsert_override(self, override: BudgetOverride) -> BudgetOverride:
        """Insert, or replace, the limit of one budget for one month."""
        ...

    async def delete_override(self, user_id: UserId, budget_id: UUID, month: date) -> bool: ...
    async def overrides_for(self, user_id: UserId, month: date) -> list[BudgetOverride]:
        """Every override of the user for ``month`` (its first day)."""
        ...

    async def overrides_of(self, user_id: UserId, budget_id: UUID) -> list[BudgetOverride]:
        """The months a budget has its own limit for, oldest first."""
        ...

    async def record_alerts(
        self, user_id: UserId, budget_id: UUID, period: date, thresholds: list[int], at: datetime
    ) -> list[int]:
        """Record thresholds reached; returns only those not recorded before."""
        ...

    # bills
    async def insert_bill(self, bill: Bill) -> None: ...
    async def list_bills(self, user_id: UserId) -> list[Bill]:
        """Active (not archived) bills."""
        ...

    async def get_bill(self, user_id: UserId, bill_id: UUID) -> Bill | None: ...
    async def archive_bill(self, user_id: UserId, bill_id: UUID, at: datetime) -> bool: ...
    async def users_with_bills(self) -> list[UserId]: ...
    async def set_bill_wallet(self, user_id: UserId, bill_id: UUID, wallet_id: UUID | None) -> None:
        """Point a bill at a wallet (a scheduled move), or at none."""
        ...

    async def count_bills_for_wallet(self, user_id: UserId, wallet_id: UUID) -> int:
        """Active bills that move money to this wallet."""
        ...

    async def repoint_bills(self, user_id: UserId, old_id: UUID, new_id: UUID | None) -> int:
        """Make every bill (archived too) that names ``old_id`` name ``new_id`` instead, or
        no wallet. Returns how many."""
        ...

    async def occurrences(
        self, user_id: UserId, bill_id: UUID, since: date
    ) -> list[BillOccurrence]:
        """Stored due dates on or after ``since``, earliest first."""
        ...

    async def get_occurrence(
        self, user_id: UserId, occurrence_id: UUID
    ) -> BillOccurrence | None: ...
    async def save_occurrence(self, occurrence: BillOccurrence) -> BillOccurrence:
        """Insert, or update the row for the same bill and due date. Returns the stored row."""
        ...

    # salary
    async def get_salary_schedule(self, user_id: UserId) -> SalarySchedule | None: ...
    async def save_salary_schedule(self, schedule: SalarySchedule) -> None:
        """Insert or replace the user's schedule."""
        ...

    async def delete_salary_schedule(self, user_id: UserId) -> bool: ...
    async def users_with_salary_schedules(self) -> list[UserId]: ...
    async def list_subscriptions(self, user_id: UserId) -> list[Subscription]: ...
    async def get_subscription(
        self, user_id: UserId, subscription_id: UUID, *, for_update: bool = False
    ) -> Subscription | None: ...
    async def insert_subscription(self, subscription: Subscription) -> bool:
        """False if this merchant already has a row (proposed, tracked or dismissed)."""
        ...

    async def update_subscription(self, subscription: Subscription) -> None: ...
    async def get_notifications(
        self, user_id: UserId, *, for_update: bool = False
    ) -> NotificationSettings:
        """The user's settings, or the defaults if they never changed them."""
        ...

    async def save_notifications(self, settings: NotificationSettings, now: datetime) -> None: ...
    async def users_to_notify(self) -> list[UserId]:
        """Across all users: everyone reachable on Telegram."""
        ...


class JobQueue(Protocol):
    async def enqueue(
        self, kind: str, payload: dict[str, Any], *, dedupe_key: str, run_at: datetime
    ) -> bool:
        """Queue a job in this transaction. False if the dedupe key was already used."""
        ...

    async def cancel(self, dedupe_key: str) -> bool:
        """Drop the job queued under this key if it hasn't started. False if none was."""
        ...


class NotificationRepository(Protocol):
    """The record of Telegram messages. Every call is scoped to one user, except the ones
    that say they are not."""

    async def insert(self, record: Notification) -> None: ...
    async def get(
        self, user_id: UserId, notification_id: UUID, *, for_update: bool = False
    ) -> Notification | None: ...
    async def update(self, record: Notification) -> None:
        """Save a record's status, send time, hold time and digest."""
        ...

    async def count_sent(
        self, user_id: UserId, start: datetime, end: datetime, *, except_kinds: Collection[str]
    ) -> int:
        """Messages sent from ``start`` up to ``end`` that count toward the day's cap: not
        urgent, and not of the kinds named."""
        ...

    async def users_with_digest_due(self, now: datetime) -> list[UserId]:
        """Across all users: who has held messages without buttons whose time has come."""
        ...

    async def due_for_digest(self, user_id: UserId, now: datetime) -> list[Notification]:
        """Held messages without buttons whose time has come, oldest first, locked."""
        ...

    async def close_held(
        self,
        user_id: UserId,
        ids: Collection[UUID],
        status: Status,
        *,
        at: datetime,
        digest_id: UUID | None = None,
    ) -> None:
        """Mark held messages digested (at ``at``, in ``digest_id``) or dropped."""
        ...

    async def recent(
        self, user_id: UserId, since: datetime, limit: int = 500
    ) -> list[Notification]:
        """Newest first."""
        ...

    async def prune(self, before: datetime) -> int:
        """Across all users: forget what was made before ``before``. Returns how many."""
        ...


class EmailRepository(Protocol):
    """Connected mailboxes and the emails swept from them."""

    async def insert_link(
        self, user_id: UserId, token_hash: str, *, expires_at: datetime, now: datetime
    ) -> None: ...
    async def link_owner(self, token_hash: str, now: datetime) -> UserId | None: ...
    async def use_link(self, token_hash: str, now: datetime) -> UserId | None: ...
    async def save_connection(self, connection: EmailConnection) -> EmailConnection: ...
    async def get_connection(
        self, user_id: UserId, connection_id: UUID, *, for_update: bool = False
    ) -> EmailConnection | None: ...
    async def list_connections(self, user_id: UserId) -> list[EmailConnection]: ...
    async def connections_to_sweep(self) -> list[EmailConnection]:
        """Across all users: for the sweep job only."""
        ...

    async def update_connection(self, connection: EmailConnection) -> None: ...
    async def delete_connection(self, user_id: UserId, connection_id: UUID) -> None: ...
    async def seen_message_ids(self, connection_id: UUID, ids: list[str]) -> set[str]: ...
    async def insert_inbound(self, email: InboundEmail) -> bool: ...
    async def unread(self, user_id: UserId, connection_id: UUID, limit: int) -> list[InboundEmail]:
        """Emails that couldn't be read and are due another try, oldest first."""
        ...

    async def get_inbound(
        self, user_id: UserId, email_id: UUID, *, for_update: bool = False
    ) -> InboundEmail | None: ...
    async def update_inbound(self, email: InboundEmail) -> None: ...
    async def count_waiting(self, user_id: UserId, start: datetime, end: datetime) -> int:
        """Receipts found in [start, end) still waiting for the user."""
        ...

    async def list_inbound(
        self, user_id: UserId, *, since: datetime, limit: int
    ) -> list[InboundEmail]: ...


class MailboxRevoked(Exception):
    """The mailbox provider no longer accepts our access (revoked or expired)."""


@dataclass(frozen=True, slots=True)
class MailboxGrant:
    address: str
    refresh_token: str


class Mailbox(Protocol):
    """Reading a connected mailbox: Gmail, or a forwarding address. The stored
    "refresh token" is whatever unlocks it (for a forwarding address, its inbox id)."""

    async def access_token(self, refresh_token: str) -> str:
        """Raises MailboxRevoked if the grant is gone."""
        ...

    async def search(self, access_token: str, query: str, *, after: datetime) -> list[str]: ...
    async def fetch(self, access_token: str, message_id: str) -> FetchedEmail: ...
    async def revoke(self, refresh_token: str) -> None: ...


class SignInMailbox(Mailbox, Protocol):
    """A provider the user signs in to (Gmail). Only receipt-like emails are fetched."""

    def authorize_url(self, *, state: str, redirect_uri: str) -> str: ...
    async def exchange(self, code: str, *, redirect_uri: str) -> MailboxGrant:
        """Raises InvalidInput if the user didn't grant read access."""
        ...


class ForwardingInboxes(Mailbox, Protocol):
    """Addresses users forward receipts to (AgentMail)."""

    async def create_inbox(self, owner: str) -> tuple[str, str]:
        """A new inbox for ``owner``: (inbox id, address)."""
        ...


class EmailReader(Protocol):
    """Screens an email cheaply, then reads a likely receipt, or an alert of money
    received, into a draft."""

    async def triage(self, email: FetchedEmail) -> Screening: ...
    async def extract(
        self, email: FetchedEmail, *, categories: Sequence[str] = (), received: bool = False
    ) -> ExpenseDraft: ...
    async def read_booking(self, email: FetchedEmail) -> BookingDraft | None:
        """A flight, hotel or train booking, cleaned and masked; None if there's none."""
        ...


class StatementPageReader(Protocol):
    """Copies the text of one scanned statement page, line by line, as printed."""

    async def transcribe(self, image: bytes) -> list[str]: ...


class Cipher(Protocol):
    """Encrypts secrets before they're stored."""

    def encrypt(self, plaintext: str) -> bytes: ...
    def decrypt(self, ciphertext: bytes) -> str: ...


class ReceiptStore(Protocol):
    """Private object storage for receipt files."""

    async def put(self, key: str, data: bytes, content_type: str) -> None: ...
    async def get(self, key: str) -> bytes: ...  # raises if the key is missing
    async def delete(self, key: str) -> None: ...
    def download_url(self, key: str, *, filename: str, expires: timedelta) -> str:
        """A link that works for ``expires``, for someone already authorised."""
        ...


@dataclass(frozen=True, slots=True)
class Transcript:
    """What a voice note said, and what hearing it took. Never kept: only the text goes on."""

    text: str
    model: str  # the model that answered (the fallback, if the first failed)
    seconds: float | None  # the audio's length, when the provider says
    cost: float | None  # USD, when the provider says


class SpeechError(Exception):
    """No model could transcribe the audio. The message never holds audio or text."""


class SpeechToText(Protocol):
    """Voice note to text (ogg, webm, m4a, aac or mp3); ``names`` help spell people."""

    async def transcribe(
        self, audio: bytes, audio_format: str, names: Sequence[str] = ()
    ) -> Transcript: ...


class MemoryRepository(Protocol):
    """What Nexus remembers, each call for one user. ``if_text``: only while the memory says
    that. ``set_subjects`` saves subjects (by id, with the text they were sorted from) only
    while unsorted and unchanged, and touches nothing else."""

    async def list_memories(
        self, user_id: UserId, kinds: tuple[MemoryKind, ...] | None = None, limit: int = 500
    ) -> list[Memory]: ...  # newest first
    async def search_memories(
        self, user_id: UserId, text: str, kinds: tuple[MemoryKind, ...], limit: int
    ) -> list[Memory]: ...
    async def insert_memory(self, memory: Memory) -> None: ...
    async def update_memory(
        self,
        user_id: UserId,
        memory_id: UUID,
        text: str,
        at: datetime,
        subjects: tuple[Subject, ...] | None = None,
        if_text: str | None = None,
    ) -> bool: ...
    async def set_subjects(
        self, user_id: UserId, updates: dict[UUID, tuple[str, tuple[Subject, ...]]]
    ) -> int: ...
    async def delete_memory(
        self, user_id: UserId, memory_id: UUID, if_text: str | None = None
    ) -> bool: ...
    async def prune_memories(self, user_id: UserId, keep: int) -> int: ...
    async def add_chat(self, lines: list[ChatLine], keep: int) -> None: ...  # keeps newest keep
    async def chat(
        self, user_id: UserId, limit: int, before: int | None = None
    ) -> list[ChatLine]: ...  # oldest first
    async def get_voice(self, user_id: UserId, *, for_update: bool = False) -> VoiceSettings: ...
    async def save_voice(  # inserts or replaces
        self, user_id: UserId, settings: VoiceSettings, now: datetime
    ) -> None: ...


class StatementRepository(Protocol):
    """Statement import: saved layouts and confirmed imports, scoped to one user."""

    async def claimed(
        self, user_id: UserId, source: Source, external_ids: list[str]
    ) -> set[str]: ...
    async def mapping_for(self, user_id: UserId, header_key: str) -> SavedMapping | None: ...
    async def list_mappings(self, user_id: UserId) -> list[SavedMapping]: ...
    async def save_mapping(self, saved: SavedMapping, mapping: dict[str, Any]) -> None: ...
    async def delete_mapping(self, user_id: UserId, mapping_id: UUID) -> bool: ...
    async def insert_import(self, record: StatementImport) -> None: ...
    async def list_imports(self, user_id: UserId, limit: int = 20) -> list[StatementImport]: ...
    async def get_import(
        self, user_id: UserId, import_id: UUID, *, for_update: bool = False
    ) -> StatementImport | None: ...
    async def mark_undone(self, user_id: UserId, import_id: UUID, at: datetime) -> None: ...


class RunRepository(Protocol):
    async def insert_run(self, run: Run) -> None: ...
    async def get_run(
        self, user_id: UserId, run_id: UUID, *, for_update: bool = False
    ) -> Run | None: ...
    async def update_run(self, run: Run) -> None: ...
    async def list_runs(self, user_id: UserId, *, since: datetime, limit: int) -> list[Run]:
        """Unfinished runs, then the latest finished since ``since``, newest first."""
        ...

    async def usage(self, user_id: UserId, since: datetime) -> Usage:
        """Runs going now, and started and spent since ``since``."""
        ...

    async def active_runs(self, user_id: UserId, kind: str) -> list[Run]:
        """The user's unfinished runs of this kind."""
        ...


@dataclass(frozen=True, slots=True)
class TripExpense:
    """Money out on a trip, with the shares of it that others owe the user."""

    transaction: Transaction
    others: Money
    category: str | None
    linked: bool  # added to the trip by hand
    day: date  # local


class TripRepository(Protocol):
    async def insert_trip(self, trip: Trip, home: str) -> None: ...
    async def update_trip(self, trip: Trip, home: str) -> None: ...
    async def delete_trip(self, user_id: UserId, trip_id: UUID) -> bool: ...
    async def set_rate_watch(
        self, user_id: UserId, trip_id: UUID, watch: RateWatch | None, today: date
    ) -> bool: ...

    async def watched_pairs(self, now: datetime) -> list[tuple[str, str]]:
        """Distinct public currency pairs across active non-demo watches."""
        ...

    async def get_trip(self, user_id: UserId, trip_id: UUID) -> Trip | None: ...
    async def list_trips(self, user_id: UserId) -> list[Trip]: ...
    async def set_link(
        self, user_id: UserId, trip_id: UUID, transaction_id: UUID, *, included: bool, at: datetime
    ) -> None: ...
    async def remove_link(self, user_id: UserId, trip_id: UUID, transaction_id: UUID) -> None: ...
    async def trip_expenses(
        self, user_id: UserId, trip: Trip, timezone: str, *, limit: int
    ) -> list[TripExpense]: ...
    async def trips_on(self, user_id: UserId, day: date) -> list[Trip]: ...
    async def insert_booking(self, booking: Booking) -> bool: ...
    async def get_booking(self, user_id: UserId, booking_id: UUID) -> Booking | None: ...
    async def booking_for_email(self, user_id: UserId, email_id: UUID) -> Booking | None: ...
    async def list_bookings(
        self, user_id: UserId, *, trip_id: UUID | None = None, unattached: bool = False
    ) -> list[Booking]: ...
    async def get_share(self, user_id: UserId, trip_id: UUID) -> Share | None: ...
    async def set_share(self, user_id: UserId, trip_id: UUID, share: Share, at: datetime) -> None:
        """Gives the trip this link, replacing any it had."""
        ...

    async def set_show_bookings(self, user_id: UserId, trip_id: UUID, show: bool) -> None: ...
    async def remove_share(self, user_id: UserId, trip_id: UUID) -> bool: ...
    async def shared_trip(self, token: str) -> tuple[Trip, Share] | None:
        """The trip a link opens, whoever's it is (the link is the permission), and
        what the link shows."""
        ...

    async def upcoming_bookings(self, user_id: UserId, since: date) -> list[Booking]: ...
    async def set_booking(
        self,
        user_id: UserId,
        booking_id: UUID,
        *,
        trip_id: UUID | None,
        transaction_id: UUID | None,
    ) -> None: ...
    async def update_booking(self, booking: Booking) -> None: ...
    async def delete_booking(self, user_id: UserId, booking_id: UUID) -> bool: ...
    async def insert_change(self, change: TripChange) -> None: ...
    async def latest_open_change(self, user_id: UserId) -> TripChange | None:
        """The newest itinerary change not undone yet, locked."""
        ...

    async def open_batch(self, user_id: UserId, batch: UUID) -> list[TripChange]:
        """The changes of one chat message not undone yet, newest first, locked."""
        ...

    async def mark_changes_undone(
        self, user_id: UserId, change_ids: list[UUID], at: datetime
    ) -> None: ...
    async def claim_reminder(self, user_id: UserId, key: str, at: datetime) -> bool: ...
    async def travellers(self, since: date) -> list[UserId]: ...
    async def place_photos(self, place_key: str) -> list[DestinationPhoto]: ...
    async def save_photo(
        self, photo: DestinationPhoto, data: bytes | None, mime: str | None
    ) -> DestinationPhoto: ...
    async def photos(self, ids: list[UUID]) -> dict[UUID, DestinationPhoto]: ...
    async def photo_file(self, photo_id: UUID) -> tuple[bytes, str] | None: ...
    async def trips_needing_photos(
        self, since: date, tried_before: datetime, *, limit: int
    ) -> list[Trip]: ...
    async def trips_needing_stop_places(self, cutoff: date, *, limit: int) -> list[Trip]: ...
    async def lock_stops(self, trip_id: UUID) -> tuple[Stop, ...] | None: ...
    async def save_stops(self, trip_id: UUID, stops: tuple[Stop, ...]) -> None: ...
    async def set_trip_photo(self, trip_id: UUID, photo_id: UUID | None, at: datetime) -> None: ...
    async def clear_trip_photo(self, user_id: UserId, trip_id: UUID) -> None: ...
    async def set_photo_choice(
        self, user_id: UserId, trip_id: UUID, photo_id: UUID | None, *, off: bool
    ) -> None: ...
    async def set_packing(
        self, user_id: UserId, trip_id: UUID, items: tuple[PackItem, ...], at: datetime
    ) -> None: ...
    async def set_todos(
        self, user_id: UserId, trip_id: UUID, todos: tuple[Todo, ...], at: datetime
    ) -> None: ...
    async def set_prep_dismissed(
        self, user_id: UserId, trip_id: UUID, keys: tuple[str, ...], at: datetime
    ) -> None: ...
    async def insert_cover(self, cover: Cover) -> None: ...
    async def update_cover(self, cover: Cover) -> None: ...
    async def get_cover(
        self, user_id: UserId, trip_id: UUID, cover_id: UUID, *, for_update: bool = False
    ) -> Cover | None: ...
    async def list_covers(self, user_id: UserId, trip_id: UUID) -> list[Cover]:
        """Oldest first."""
        ...

    async def delete_cover(self, user_id: UserId, trip_id: UUID, cover_id: UUID) -> bool: ...
    async def set_hop_modes(
        self, user_id: UserId, trip_id: UUID, modes: dict[str, str]
    ) -> None: ...
    async def set_split_evenly(self, user_id: UserId, trip_id: UUID, on: bool) -> None: ...
    async def set_not_split(
        self, user_id: UserId, trip_id: UUID, ids: tuple[UUID, ...]
    ) -> None: ...
    async def insert_payment(self, payment: PaidByOther) -> None: ...
    async def update_payment(self, payment: PaidByOther) -> None: ...
    async def get_payment(
        self, user_id: UserId, trip_id: UUID, payment_id: UUID, *, for_update: bool = False
    ) -> PaidByOther | None: ...
    async def list_payments(self, user_id: UserId, trip_id: UUID) -> list[PaidByOther]: ...
    async def trip_people(self, user_id: UserId, limit: int) -> list[tuple[str, datetime]]:
        """Travelling companions and people who paid for a trip, with when their trip or
        payment was last written; newest first, at most ``limit`` trips and payments each
        (a name can come up more than once)."""
        ...

    async def delete_payment(self, user_id: UserId, trip_id: UUID, payment_id: UUID) -> bool: ...
    async def set_payment_settled(
        self, user_id: UserId, trip_id: UUID, payment_id: UUID, at: datetime | None
    ) -> None: ...

    # --- sharing a trip's plan with other people ---------------------------------
    async def trip_access(self, actor_id: UserId, trip_id: UUID) -> TripAccess | None:
        """What ``actor_id`` may do on the trip: owner if it is theirs, member if they
        were added to it, None for anyone else (and for a trip that doesn't exist)."""
        ...

    async def booking_access(self, actor_id: UserId, booking_id: UUID) -> TripAccess | None:
        """The same for a booking, through the trip it is on. A booking on no trip is
        reachable by its owner only."""
        ...

    async def list_member_trips(self, member_id: UserId) -> list[tuple[Trip, str | None]]:
        """The trips someone was added to (not their own), each with its owner's name."""
        ...

    async def owner_name(self, owner_id: UserId) -> str | None: ...
    async def list_members(self, owner_id: UserId, trip_id: UUID) -> list[TripMember]:
        """The owner first, then the members in the order they joined."""
        ...

    async def count_members(self, trip_id: UUID) -> int: ...
    async def add_member(
        self,
        owner_id: UserId,
        trip_id: UUID,
        member_id: UserId,
        invite_id: UUID | None,
        at: datetime,
    ) -> bool:
        """False when they were members already."""
        ...

    async def remove_member(self, owner_id: UserId, trip_id: UUID, member_id: UserId) -> bool: ...
    async def insert_trip_invite(self, invite: TripInvite) -> None: ...
    async def get_trip_invite(
        self, token_hash: str, *, for_update: bool = False
    ) -> TripInvite | None: ...
    async def list_open_trip_invites(
        self, owner_id: UserId, trip_id: UUID, now: datetime
    ) -> list[TripInvite]:
        """Links that can still be used, oldest first."""
        ...

    async def revoke_trip_invite(
        self, owner_id: UserId, trip_id: UUID, invite_id: UUID, at: datetime
    ) -> bool: ...
    async def redeem_trip_invite(self, invite_id: UUID, user_id: UserId, at: datetime) -> bool:
        """False when it was redeemed or revoked meanwhile."""
        ...

    async def add_activity(
        self, owner_id: UserId, trip_id: UUID, actor_id: UserId, summary: str, at: datetime
    ) -> None: ...
    async def list_activity(self, owner_id: UserId, trip_id: UUID, *, limit: int) -> list[Activity]:
        """Newest first."""
        ...

    async def digest_state(self, trip_id: UUID, *, for_update: bool = False) -> DigestState | None:
        """None when the trip is gone. ``for_update`` holds the trip so that a change
        being recorded and a summary being made can't miss each other."""
        ...

    async def set_digest_at(self, trip_id: UUID, at: datetime) -> None: ...
    async def changes_by_others(
        self, owner_id: UserId, trip_id: UUID, *, after: datetime | None, until: datetime | None
    ) -> list[Activity]:
        """What anyone but the owner changed after ``after`` up to ``until`` (both
        optional), oldest first."""
        ...


class GymRepository(Protocol):
    """Gym: the exercise catalogue (shared by every user) and one user's training data."""

    async def get_exercise(self, exercise_id: str) -> Exercise | None: ...
    async def find_exercises(
        self,
        *,
        text: str | None = None,
        muscle: Muscle | None = None,
        equipment: Equipment | None = None,
        level: Level | None = None,
    ) -> list[Exercise]:
        """Everything passing the filters, unranked; the name contains every word of ``text``."""
        ...

    async def upsert_exercises(self, catalogue: list[Exercise]) -> int:
        """Insert new and update changed exercises, never delete; returns rows written."""
        ...

    async def get_exercises(self, ids: Sequence[str]) -> dict[str, Exercise]:
        """The known ones among ``ids``, in one query; unknown ids are left out."""
        ...

    # Everything below is one user's: every query filters on ``user_id``.

    async def health_consent(self, user_id: UserId) -> datetime | None:
        """When they agreed to Nexus keeping their health data; None if not (or withdrawn)."""
        ...

    async def set_health_consent(self, user_id: UserId, at: datetime | None) -> None: ...

    async def weight_unit(self, user_id: UserId) -> WeightUnit | None:
        """The unit they chose to log weights in; None if they haven't."""
        ...

    async def set_weight_unit(self, user_id: UserId, unit: WeightUnit) -> None: ...
    async def add_routine(self, routine: Routine) -> None: ...
    async def update_routine(self, routine: Routine) -> bool: ...
    async def get_routine(self, user_id: UserId, routine_id: UUID) -> Routine | None: ...
    async def list_routines(self, user_id: UserId) -> list[Routine]: ...
    async def routine_ids(self, user_id: UserId, ids: Sequence[UUID]) -> set[UUID]:
        """Which of ``ids`` are this user's routines."""
        ...

    async def delete_routine(self, user_id: UserId, routine_id: UUID) -> bool:
        """Workouts that followed it stay, with no routine."""
        ...

    async def get_plan(self, user_id: UserId) -> TrainingPlan | None: ...
    async def save_plan(self, plan: TrainingPlan, at: datetime) -> None:
        """Insert or replace the user's one plan."""
        ...

    async def add_workout(self, workout: Workout) -> None: ...
    async def get_workout(self, user_id: UserId, workout_id: UUID) -> Workout | None: ...
    async def update_workout(self, workout: Workout) -> bool:
        """Change its end and note."""
        ...

    async def delete_workout(self, user_id: UserId, workout_id: UUID) -> bool:
        """Its sets go with it."""
        ...

    async def open_workout(self, user_id: UserId) -> Workout | None:
        """The newest workout not yet finished."""
        ...

    async def last_routine_workout(self, user_id: UserId) -> Workout | None:
        """The newest workout that followed a routine."""
        ...

    async def list_workouts(
        self, user_id: UserId, *, start: datetime | None = None, end: datetime | None = None
    ) -> list[Workout]:
        """Those that started in ``[start, end)``, newest first."""
        ...

    async def add_set(self, user_id: UserId, entry: SetEntry) -> None: ...
    async def get_set(self, user_id: UserId, set_id: UUID) -> SetEntry | None: ...
    async def update_set(self, user_id: UserId, entry: SetEntry) -> bool:
        """Change everything but its id, workout and position."""
        ...

    async def delete_set(self, user_id: UserId, set_id: UUID) -> bool: ...
    async def sets_of_workouts(
        self, user_id: UserId, workout_ids: Sequence[UUID]
    ) -> dict[UUID, list[SetEntry]]:
        """Each workout's sets in the order logged (an empty list for one with none)."""
        ...

    async def next_position(self, user_id: UserId, workout_id: UUID) -> int: ...
    async def last_set(self, user_id: UserId, workout_id: UUID) -> SetEntry | None:
        """The set with the highest position."""
        ...

    async def sets_of_exercises(
        self,
        user_id: UserId,
        exercise_ids: Sequence[str],
        *,
        before: datetime | None = None,
        exclude_workout: UUID | None = None,
    ) -> list[SetEntry]:
        """Oldest first; ``before`` keeps those done earlier than it."""
        ...

    async def sets_between(self, user_id: UserId, start: datetime, end: datetime) -> list[SetEntry]:
        """Sets done in ``[start, end)``, oldest first."""
        ...

    async def get_training_profile(self, user_id: UserId) -> TrainingProfile | None: ...
    async def save_training_profile(
        self, user_id: UserId, profile: TrainingProfile, at: datetime
    ) -> None:
        """Insert or replace the user's coach inputs."""
        ...

    async def add_workout_suggestion(self, suggestion: WorkoutSuggestion) -> None: ...
    async def get_workout_suggestion(
        self, user_id: UserId, suggestion_id: UUID, *, since: datetime
    ) -> WorkoutSuggestion | None:
        """The user's suggestion, unless it was made before ``since``."""
        ...


class FoodRepository(Protocol):
    """Food logging: the shared food database and one user's meals. Every meal query filters
    on ``user_id``."""

    async def get_food(self, food_id: str) -> Food | None: ...
    async def get_foods(self, ids: Sequence[str]) -> dict[str, Food]: ...
    async def find_foods(self, text: str, *, limit: int) -> list[Food]:
        """Foods whose name or an alias contains every word of ``text``, unranked, at most
        ``limit`` of them (the shortest names first). The caller ranks them."""
        ...

    async def upsert_foods(self, foods: Sequence[Food]) -> int:
        """Insert new and update changed foods, never delete; returns rows written."""
        ...

    async def add_meal(self, entry: MealEntry) -> None: ...
    async def replace_meal(self, entry: MealEntry) -> bool:
        """Overwrite the entry's fields and replace all its items."""
        ...

    async def delete_meal(self, user_id: UserId, meal_id: UUID) -> bool: ...
    async def get_meal(self, user_id: UserId, meal_id: UUID) -> MealEntry | None: ...
    async def latest_meal_since(self, user_id: UserId, since: datetime) -> MealEntry | None:
        """The meal the user logged (``created_at``) most recently, if at or after ``since``."""
        ...

    async def list_meals(
        self, user_id: UserId, *, start: datetime, end: datetime, limit: int
    ) -> list[MealEntry]:
        """Meals eaten in ``[start, end)``, oldest first."""
        ...

    async def find_user_food(self, user_id: UserId, key: str) -> UserFood | None:
        """The user's own dish named ``key`` (a ``dish_key``) or having it as an alias."""
        ...

    async def get_user_food(self, user_id: UserId, dish_id: UUID) -> UserFood | None: ...
    async def list_user_foods(self, user_id: UserId) -> list[UserFood]: ...
    async def save_user_food(self, dish: UserFood) -> None:
        """Insert the dish, or replace the user's dish of the same name."""
        ...

    async def delete_user_food(self, user_id: UserId, dish_id: UUID) -> bool: ...
    async def delete_user_food_named(self, user_id: UserId, key: str) -> None: ...
    async def add_food_fix_undo(
        self,
        user_id: UserId,
        token: str,
        snapshot: dict[str, Any],
        at: datetime,
        *,
        since: datetime,
    ) -> None:
        """Keep what a correction changed under ``token``, for an Undo button. Also clears this
        user's entries made before ``since``."""
        ...

    async def take_food_fix_undo(
        self, user_id: UserId, token: str, *, since: datetime
    ) -> dict[str, Any] | None:
        """Use up an entry made at or after ``since``; None when it is unknown, used or old."""
        ...


class HealthRepository(Protocol):
    """Health foundation: one user's samples, profile and consent scopes. Every query filters
    on ``user_id``. The master consent (``users.health_consent_at``) is on ``GymRepository``."""

    async def active_scopes(self, user_id: UserId) -> frozenset[ConsentScope]:
        """The scopes granted and not withdrawn."""
        ...

    async def scope_states(
        self, user_id: UserId
    ) -> dict[ConsentScope, tuple[datetime, datetime | None]]:
        """Each scope ever granted: when, and when withdrawn (None while active)."""
        ...

    async def grant_scope(self, user_id: UserId, scope: ConsentScope, at: datetime) -> None:
        """Grant it, or grant it again after withdrawing (a scope already active is kept)."""
        ...

    async def withdraw_scope(self, user_id: UserId, scope: ConsentScope, at: datetime) -> None:
        """Mark it withdrawn; nothing happens for a scope that isn't active."""
        ...

    async def get_sample(self, user_id: UserId, sample_id: UUID) -> Sample | None: ...
    async def find_manual(
        self, user_id: UserId, kind: SampleKind, start_at: datetime
    ) -> Sample | None:
        """The typed or chat entry of this kind at exactly this start."""
        ...

    async def add_sample(self, sample: Sample) -> None: ...
    async def upsert_imported(self, sample: Sample) -> Sample:
        """Insert, or update the value, unit and times of the sample with the same user, source
        and external id; returns what is stored (keeping the first id and created_at)."""
        ...

    async def update_sample(self, sample: Sample) -> bool:
        """Change value, unit and times."""
        ...

    async def delete_sample(self, user_id: UserId, sample_id: UUID) -> bool: ...
    async def list_samples(
        self,
        user_id: UserId,
        *,
        kind: SampleKind | None,
        start: datetime,
        end: datetime,
        limit: int,
    ) -> list[Sample]:
        """Those starting in ``[start, end)``, newest first."""
        ...

    async def latest_sample(
        self, user_id: UserId, kind: SampleKind, *, until: datetime
    ) -> Sample | None:
        """The one with the latest start at or before ``until``."""
        ...

    async def get_profile(self, user_id: UserId) -> HealthProfile | None: ...
    async def save_profile(self, profile: HealthProfile) -> None:
        """Insert or replace the user's one profile."""
        ...

    async def delete_profile(self, user_id: UserId) -> None: ...
    async def add_profile_undo(
        self, user_id: UserId, token: str, previous: HealthProfile | None, at: datetime
    ) -> None:
        """Keep the profile as it was (None: there was none) under ``token``, for an Undo
        button. Also clears this user's entries past the 30 minutes they last."""
        ...

    async def take_profile_undo(
        self, user_id: UserId, token: str, *, now: datetime
    ) -> tuple[bool, HealthProfile | None]:
        """Use up an entry under 30 minutes old: (True, the profile it was, None for none), or
        (False, None) when it is unknown, used or too old."""
        ...

    async def last_safety_event(self, user_id: UserId, kind: str) -> datetime | None:
        """When a signal of this kind was last recorded."""
        ...

    async def add_safety_event(self, user_id: UserId, kind: str, at: datetime) -> None:
        """Record that a signal fired (kind and time only)."""
        ...


class InvestmentRepository(Protocol):
    async def list_holdings(self, user_id: UserId) -> list[Holding]: ...
    async def save_position(self, user_id: UserId, position: Position, at: datetime) -> None:
        """Insert or replace the user's position in this stock."""
        ...

    async def remove_position(self, user_id: UserId, symbol: str) -> bool: ...
    async def insert_draft(self, draft: HoldingsDraft) -> None: ...
    async def get_draft(
        self, user_id: UserId, draft_id: UUID, *, for_update: bool = False
    ) -> HoldingsDraft | None: ...
    async def latest_waiting_draft(self, user_id: UserId) -> HoldingsDraft | None: ...
    async def set_draft_status(
        self, user_id: UserId, draft_id: UUID, status: DraftStatus
    ) -> None: ...

    # Market data, shared by every user.
    async def held_symbols(self) -> list[str]:
        """Across all users: every stock someone holds."""
        ...

    async def fetched(self, symbols: list[str]) -> dict[str, datetime]: ...
    async def last_bar_day(self, symbol: str) -> date | None: ...
    async def save_bars(
        self,
        symbol: str,
        bars: list[Bar],
        *,
        known: bool,
        at: datetime,
        full_history: bool = False,
    ) -> None: ...
    async def has_dividend_history(self, symbol: str) -> bool: ...
    async def dividends_since(self, symbols: list[str], since: date) -> list[Bar]: ...
    async def insert_trade(self, trade: Trade) -> None: ...
    async def list_trades(self, user_id: UserId, symbol: str | None = None) -> list[Trade]: ...
    async def insert_dividend(self, dividend: Dividend) -> bool:
        """False when that dividend is already recorded."""
        ...

    async def list_dividends(self, user_id: UserId) -> list[Dividend]: ...
    async def holders(self, symbol: str) -> list[Holding]:
        """Across all users: who holds this stock now."""
        ...

    async def latest_bars(self, symbols: list[str], count: int = 2) -> dict[str, list[Bar]]:
        """Each stock's last ``count`` days of prices, newest first."""
        ...

    async def tracked_symbols(self) -> list[str]:
        """Across all users: every stock someone holds or watches, or has an open plan for
        with Keep fresh on."""
        ...

    async def upsert_quotes(self, quotes: list[Quote], *, at: datetime) -> None:
        """Keep each stock's latest quote, noting when it was fetched."""
        ...

    async def quotes(self, symbols: list[str]) -> dict[str, Quote]: ...
    async def quotes_fetched(self, symbols: list[str]) -> dict[str, datetime]:
        """When each stock's quote was last fetched; those never fetched are left out."""
        ...

    async def unlisted(self, symbols: list[str]) -> set[str]:
        """Those the price provider doesn't list."""
        ...

    async def bars(self, symbol: str, count: int) -> list[Bar]:
        """A stock's last ``count`` days of prices, oldest first."""
        ...

    async def list_watch(self, user_id: UserId) -> list[str]: ...
    async def add_watch(self, user_id: UserId, symbol: str, at: datetime) -> bool:
        """False when the user already watches it."""
        ...

    async def remove_watch(self, user_id: UserId, symbol: str) -> bool: ...
    async def news_fetched(self, symbols: list[str]) -> dict[str, datetime]: ...
    async def save_news(
        self,
        symbol: str,
        items: list[NewsItem],
        earnings: list[EarningsDate],
        *,
        at: datetime,
    ) -> None: ...
    async def purge_news(self, before: datetime) -> int: ...
    async def recent_news(self, symbol: str, limit: int) -> list[NewsItem]: ...
    async def upcoming_earnings(
        self, symbols: list[str], since: date
    ) -> dict[str, EarningsDate]: ...
    async def past_earnings(self, symbol: str, since: date, before: date) -> list[EarningsDate]: ...
    async def insert_plan(self, plan: SavedPlan) -> None: ...
    async def list_plans(
        self, user_id: UserId, *, symbol: str | None = None, limit: int = 50
    ) -> list[SavedPlan]:
        """Newest first."""
        ...

    async def get_plan(self, user_id: UserId, plan_id: UUID) -> SavedPlan | None: ...
    async def plans_to_follow(self) -> list[SavedPlan]:
        """Across all users: open plans that make a call worth following."""
        ...

    async def save_followed(
        self, user_id: UserId, plan_id: UUID, followed: Followed, *, at: datetime
    ) -> None: ...
    async def set_plan_alerts(self, user_id: UserId, plan_id: UUID, on: bool) -> bool: ...
    async def plans_to_refresh(self) -> list[SavedPlan]:
        """Across all users: open plans with Keep fresh on, oldest first."""
        ...

    async def set_plan_keep_fresh(self, user_id: UserId, plan_id: UUID, on: bool) -> bool:
        """False when the user has no such open plan."""
        ...

    async def mark_refresh_check(self, user_id: UserId, plan_id: UUID, at: datetime) -> None: ...
    async def refresh_checks_since(self, user_id: UserId, since: datetime) -> int:
        """How many of the user's plans were sent for an automatic refresh since."""
        ...

    async def close_refreshed(self, user_id: UserId, plan_id: UUID, *, at: datetime) -> bool:
        """Close an open plan its refresh replaced; False if it had finished meanwhile."""
        ...

    async def open_kept_fresh_plans(self, user_id: UserId, symbol: str) -> list[SavedPlan]:
        """The user's open plans for a stock with Keep fresh on, newest first."""
        ...

    async def replaced_by(self, user_id: UserId, plan_id: UUID) -> SavedPlan | None:
        """The user's newest plan that replaced this one (its ``refreshed_from``)."""
        ...

    # Alerts during the US session, once per user, stock, kind and trading day.
    async def insert_alert(self, alert: MarketAlert) -> bool:
        """False when the user already has an alert of this kind for the stock that day."""
        ...

    async def alert_exists(
        self, user_id: UserId, symbol: str, kind: AlertKind, day: date
    ) -> bool: ...
    async def alerts_on(self, user_id: UserId, day: date) -> list[MarketAlert]:
        """All the user's alerts of this trading day, sent or held, oldest first."""
        ...

    async def unsent_alerts(self, user_id: UserId, day: date) -> list[MarketAlert]:
        """The alerts of this trading day held for the morning summary, oldest first."""
        ...

    async def mark_alerts_sent(
        self, user_id: UserId, alert_ids: list[UUID], at: datetime
    ) -> None: ...


class RateRepository(Protocol):
    """Exchange rates already looked up, shared by all users (public reference data)."""

    async def stored_rate(self, base: str, quote: str, day: date) -> Rate | None: ...
    async def latest_rate_on_or_before(self, base: str, quote: str, on: date) -> Rate | None:
        """The newest kept rate for the pair published on or before ``on``, whichever day
        it was asked for; never a later one."""
        ...

    async def save_rate(self, day: date, rate: Rate) -> None:
        """Keep ``rate`` as the answer for ``day``; a rate already kept stays."""
        ...


class WebRepository(Protocol):
    """Web search answers kept for a while, and the credits used each month, shared by
    all users: the pages are public and the questions carry nothing of the user's."""

    async def cached(self, key: str, now: datetime) -> dict[str, Any] | None: ...
    async def keep(
        self, key: str, body: dict[str, Any], expires_at: datetime, now: datetime
    ) -> None: ...
    async def credits(self, month: date) -> dict[str, int]:
        """Credits used in ``month`` (its first day), by product."""
        ...

    async def add_credits(self, month: date, product: str, credits: int) -> None: ...
    async def reserve_serp(
        self, month: date, monthly_cap: int, user_id: UUID | None, day: date, daily_cap: int
    ) -> str:
        """Count one SerpApi search before it is made: "ok", "day" (the user's limit for the
        day is reached) or "month" (the app's); the last two count nothing. Atomic:
        searches at the same moment never pass a cap. The caller commits only on "ok"."""
        ...


class ExternalCacheRepository(Protocol):
    """Answers from outside services kept for a while, shared by all users: the key is a
    hash of what was asked and the value only the answer."""

    async def cached_values(self, keys: list[str], now: datetime) -> dict[str, Any]:
        """The unexpired values for a batch of cache keys."""
        ...

    async def cached(self, key: str, now: datetime) -> tuple[Any, datetime] | None:
        """The answer kept under ``key`` and when it goes stale, unless it already has."""
        ...

    async def keep(
        self, key: str, kind: str, value: Any, expires_at: datetime, now: datetime
    ) -> None:
        """Keep ``value`` until ``expires_at`` (replacing any older answer), and remove
        some answers that went stale before ``now``."""
        ...


class UserDataRepository(Protocol):
    """Everything tied to one user, for "Export all my data" and "Delete my data". Every
    call is scoped to one user; the tables are named in ``application.user_data``."""

    async def rows(self, user_id: UserId, table: str) -> list[dict[str, Any]]:
        """All of the user's rows in ``table`` (deleted and archived ones too), as plain
        values. Columns that hold a secret (tokens, hashes, encrypted grants) are left out."""
        ...

    async def erase(self, user_id: UserId, *, chat_thread: str) -> None:
        """Remove every row tied to the user, children before parents, and the chat
        checkpoints of ``chat_thread``, the users row last. Run it in a transaction that
        is then committed or rolled back as one."""
        ...


class UnitOfWork(Protocol):
    """One database transaction. Single use: enter it once per use case."""

    @property
    def ledger(self) -> LedgerRepository: ...
    @property
    def planning(self) -> PlanningRepository: ...
    @property
    def jobs(self) -> JobQueue: ...
    @property
    def email(self) -> EmailRepository: ...
    @property
    def notifications(self) -> NotificationRepository: ...
    @property
    def memory(self) -> MemoryRepository: ...
    @property
    def statements(self) -> StatementRepository: ...
    @property
    def runs(self) -> RunRepository: ...
    @property
    def gym(self) -> GymRepository: ...
    @property
    def health(self) -> HealthRepository: ...
    @property
    def food(self) -> FoodRepository: ...
    @property
    def investments(self) -> InvestmentRepository: ...
    @property
    def trips(self) -> TripRepository: ...
    @property
    def rates(self) -> RateRepository: ...
    @property
    def web(self) -> WebRepository: ...
    @property
    def external_cache(self) -> ExternalCacheRepository: ...
    @property
    def user_data(self) -> UserDataRepository: ...

    async def __aenter__(self) -> Self: ...
    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None: ...
    async def commit(self) -> None: ...
