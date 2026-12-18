"""Schema, as SQLAlchemy Core tables. Alembic migrations must match this.

Child tables carry ``user_id`` and reference their parent by
``(id, user_id)``, so the database itself refuses cross-tenant links.
"""

import uuid
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    String,
    Table,
    Text,
    Time,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.sql.elements import ColumnElement

metadata = MetaData(
    naming_convention={
        "ix": "ix_%(table_name)s_%(column_0_N_name)s",
        "uq": "uq_%(table_name)s_%(column_0_N_name)s",
        "ck": "ck_%(table_name)s_%(constraint_name)s",
        "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
        "pk": "pk_%(table_name)s",
    }
)

MONEY = Numeric(19, 4, asdecimal=True)
CURRENCY = String(3)
TZ = DateTime(timezone=True)


def _uuid_pk() -> Column[uuid.UUID]:
    return Column("id", UUID(as_uuid=True), primary_key=True)


def _user_fk() -> Column[uuid.UUID]:
    return Column("user_id", UUID(as_uuid=True), nullable=False)


users = Table(
    "users",
    metadata,
    _uuid_pk(),
    # Null for an account that signed up another way (migration 0073); the person's ways of
    # signing in are ``user_identities``. Demo accounts' made-up ids are negative.
    Column("telegram_user_id", BigInteger, unique=True),
    Column("telegram_chat_id", BigInteger),
    Column("timezone", Text, nullable=False),
    Column("home_currency", CURRENCY, nullable=False),
    Column("role", Text, nullable=False),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    # Set when a member redeems an invite; owners always have web access.
    Column("web_access_granted_at", TZ),
    # What other people see for them on a shared trip: their Telegram first name (and
    # last initial), refreshed on every web sign-in (migration 0046).
    Column("display_name", Text),
    # Whether the owner of a shared trip is told on Telegram when someone else changes
    # it (migration 0047).
    Column("trip_activity_alerts", Boolean, nullable=False, server_default=text("true")),
    # When they put away Home's setup checklist (migration 0052); null while it is shown.
    Column("setup_dismissed_at", TZ),
    # Where they live, the zone they go back to (migration 0055). ``timezone`` above is the
    # CURRENT zone: it follows their phone, what they say in chat, or their trip.
    Column("home_timezone", Text, nullable=False),
    # What set the current zone, and when their phone or they last said where they are.
    Column("timezone_source", Text, nullable=False, server_default=text("'home'")),
    Column("timezone_set_at", TZ),
    # A public-demo account (migration 0063): when it ends; null for a real user. A demo's
    # Telegram id is made up and negative, and it has no chat. The counters are what it has
    # used of its small allowances.
    Column("demo_expires_at", TZ),
    Column("demo_messages", Integer, nullable=False, server_default=text("0")),
    Column("demo_voice", Integer, nullable=False, server_default=text("0")),
    Column("demo_photos", Integer, nullable=False, server_default=text("0")),
    # The wallet (usually a card) a new expense is paid with when none is said (migration
    # 0065), one of the user's own. Set null if the wallet is deleted. Wallets point back
    # at users, so this foreign key is added after both tables exist (``use_alter``).
    Column("usual_card_wallet_id", UUID(as_uuid=True)),
    # Whether they keep track of which card paid (migration 0066): off ("simple mode") unless
    # they turn it on. Nothing stored is touched when it is off.
    Column("track_cards", Boolean, nullable=False, server_default=text("false")),
    # Whether they were asked about turning it on from an email's card, or set it themselves
    # (migration 0067): they are asked once and never nagged.
    Column("card_tracking_asked", Boolean, nullable=False, server_default=text("false")),
    # Whether Invest and Travel show in the web menu (migration 0068). Null: not decided, hidden
    # until first used in chat. True: shown. False: switched off, never turned on by itself.
    Column("show_invest", Boolean),
    Column("show_travel", Boolean),
    # Health (migration 0075): the same, and when they agreed to Nexus keeping their health
    # data (null: not agreed, or withdrawn).
    Column("show_health", Boolean),
    Column("health_consent_at", TZ),
    # The unit they log weights in, 'kg' or 'lb' (migration 0079); null: no choice, so kg.
    Column("weight_unit", Text),
    # Their address, lower-case, when they signed up with email (migration 0073); else null.
    Column("email", Text),
    ForeignKeyConstraint(
        ["usual_card_wallet_id", "id"],
        ["wallets.id", "wallets.user_id"],
        ondelete="SET NULL (usual_card_wallet_id)",
        use_alter=True,
    ),
    CheckConstraint("role IN ('owner', 'member', 'guest')", name="role"),
    CheckConstraint("timezone_source IN ('home', 'phone', 'chat', 'trip')", name="timezone_source"),
    CheckConstraint("home_currency ~ '^[A-Z]{3}$'", name="home_currency"),
    CheckConstraint("demo_expires_at IS NULL OR telegram_user_id < 0", name="demo_telegram_id"),
    CheckConstraint("email IS NULL OR email = lower(email)", name="email_lower"),
    Index("uq_users_email", "email", unique=True, postgresql_where=text("email IS NOT NULL")),
    CheckConstraint(
        "demo_messages >= 0 AND demo_voice >= 0 AND demo_photos >= 0", name="demo_counts"
    ),
    Index(
        "ix_users_demo_expires_at",
        "demo_expires_at",
        postgresql_where=text("demo_expires_at IS NOT NULL"),
    ),
)

categories = Table(
    "categories",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("name", Text, nullable=False),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    UniqueConstraint("id", "user_id"),
    Index("uq_categories_user_id_lower_name", "user_id", func.lower(text("name")), unique=True),
)

# A named place money sits (a label: no balance is kept). Every user has exactly one
# of kind 'spending', the account the budget watches.
wallets = Table(
    "wallets",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("name", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("match_words", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    # Card details (migration 0065), only for kind 'card' and all optional. Never more than
    # the card's last four digits.
    Column("issuer", Text),
    Column("product", Text),
    Column("network", Text),
    Column("last4", Text),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    UniqueConstraint("id", "user_id"),
    CheckConstraint(
        "kind IN ('spending', 'investment', 'savings', 'card', 'cash', 'other')", name="kind"
    ),
    CheckConstraint("last4 IS NULL OR last4 ~ '^[0-9]{4}$'", name="last4"),
    CheckConstraint(
        "network IS NULL OR network IN ('visa', 'mastercard', 'amex', 'other')", name="network"
    ),
    CheckConstraint("issuer IS NULL OR char_length(issuer) <= 40", name="issuer_length"),
    CheckConstraint("product IS NULL OR char_length(product) <= 60", name="product_length"),
    CheckConstraint(
        "kind = 'card' OR (issuer IS NULL AND product IS NULL AND network IS NULL "
        "AND last4 IS NULL)",
        name="card_details",
    ),
    Index("uq_wallets_user_id_lower_name", "user_id", func.lower(text("name")), unique=True),
    Index(
        "uq_wallets_user_id_spending",
        "user_id",
        unique=True,
        postgresql_where=text("kind = 'spending'"),
    ),
    Index(
        "uq_wallets_user_id_cash",
        "user_id",
        unique=True,
        postgresql_where=text("kind = 'cash'"),
    ),
)

# A word or phrase that files new expenses under a category. Archived, never
# deleted, so transactions it filed can still explain themselves.
category_rules = Table(
    "category_rules",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("pattern", Text, nullable=False),
    Column("category_id", UUID(as_uuid=True), nullable=False),
    Column("explanation", Text, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    Column("archived_at", TZ),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(["category_id", "user_id"], ["categories.id", "categories.user_id"]),
    UniqueConstraint("id", "user_id"),
    CheckConstraint("char_length(pattern) BETWEEN 2 AND 60", name="pattern_length"),
    Index(
        "uq_category_rules_user_id_pattern",
        "user_id",
        "pattern",
        unique=True,
        postgresql_where=text("archived_at IS NULL"),
    ),
)

transactions = Table(
    "transactions",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("direction", Text, nullable=False),
    Column("amount", MONEY, nullable=False),
    Column("currency", CURRENCY, nullable=False),
    Column("occurred_at", TZ, nullable=False),
    Column("counterparty", Text),
    Column("category_id", UUID(as_uuid=True)),
    Column("notes", Text),
    Column("status", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    Column("deleted_at", TZ),
    Column("category_rule_id", UUID(as_uuid=True)),
    # A move (direction 'move') is money between two of the user's own wallets; in and
    # out rows have neither. ``received_*`` is what arrived when it differs from what
    # left (another currency, or a fee).
    Column("from_wallet_id", UUID(as_uuid=True)),
    Column("to_wallet_id", UUID(as_uuid=True)),
    Column("received_amount", MONEY),
    Column("received_currency", CURRENCY),
    # Money out only (migration 0065): the wallet, usually a card, it was paid with. Set
    # null if the wallet is deleted. Metadata: it changes no total.
    Column("paid_with_wallet_id", UUID(as_uuid=True)),
    # The client's idempotency key for a manual entry (migration 0071): one transaction per
    # user and key, so an entry saved offline and sent twice is recorded once.
    Column("client_ref", Text),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(["category_id", "user_id"], ["categories.id", "categories.user_id"]),
    ForeignKeyConstraint(
        ["category_rule_id", "user_id"], ["category_rules.id", "category_rules.user_id"]
    ),
    ForeignKeyConstraint(["from_wallet_id", "user_id"], ["wallets.id", "wallets.user_id"]),
    ForeignKeyConstraint(["to_wallet_id", "user_id"], ["wallets.id", "wallets.user_id"]),
    ForeignKeyConstraint(
        ["paid_with_wallet_id", "user_id"],
        ["wallets.id", "wallets.user_id"],
        ondelete="SET NULL (paid_with_wallet_id)",
    ),
    UniqueConstraint("id", "user_id"),
    CheckConstraint(
        "category_rule_id IS NULL OR category_id IS NOT NULL", name="rule_needs_category"
    ),
    CheckConstraint("direction IN ('in', 'out', 'move')", name="direction"),
    CheckConstraint(
        "(direction = 'move' AND from_wallet_id IS NOT NULL AND to_wallet_id IS NOT NULL "
        "AND from_wallet_id <> to_wallet_id) "
        "OR (direction <> 'move' AND from_wallet_id IS NULL AND to_wallet_id IS NULL)",
        name="move_wallets",
    ),
    CheckConstraint(
        "direction <> 'move' OR (category_id IS NULL AND category_rule_id IS NULL)",
        name="move_no_category",
    ),
    CheckConstraint(
        "(received_amount IS NULL) = (received_currency IS NULL)", name="received_pair"
    ),
    CheckConstraint("received_amount IS NULL OR received_amount > 0", name="received_positive"),
    CheckConstraint("paid_with_wallet_id IS NULL OR direction = 'out'", name="paid_with_out"),
    CheckConstraint("amount > 0", name="amount_positive"),
    CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
    CheckConstraint("status IN ('confirmed', 'pending')", name="status"),
    CheckConstraint("source IN ('text', 'photo', 'email', 'import', 'manual')", name="source"),
    Index("ix_transactions_user_id_occurred_at", "user_id", "occurred_at"),
    Index(
        "ix_transactions_user_id_paid_with_wallet_id_occurred_at",
        "user_id",
        "paid_with_wallet_id",
        "occurred_at",
    ),
    Index(
        "uq_transactions_user_id_client_ref",
        "user_id",
        "client_ref",
        unique=True,
        postgresql_where=text("client_ref IS NOT NULL"),
    ),
)

# A receipt file in the private bucket. Its visibility and purge follow its
# transaction (see nexus.domain.receipts); an unclaimed one is a declined photo.
receipts = Table(
    "receipts",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("transaction_id", UUID(as_uuid=True)),
    Column("object_key", Text, nullable=False),
    Column("content_type", Text, nullable=False),
    Column("size_bytes", Integer, nullable=False),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(
        ["transaction_id", "user_id"], ["transactions.id", "transactions.user_id"]
    ),
    UniqueConstraint("object_key"),
    CheckConstraint("size_bytes > 0", name="size_positive"),
    CheckConstraint("object_key LIKE 'receipts/' || user_id || '/%'", name="key_owner"),
    Index(
        "uq_receipts_transaction_id",
        "transaction_id",
        unique=True,
        postgresql_where=text("transaction_id IS NOT NULL"),
    ),
    Index("ix_receipts_created_at", "created_at"),
)

transaction_sources = Table(
    "transaction_sources",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    _user_fk(),
    Column("source", Text, nullable=False),
    Column("external_id", Text, nullable=False),
    Column("transaction_id", UUID(as_uuid=True)),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(
        ["transaction_id", "user_id"], ["transactions.id", "transactions.user_id"]
    ),
    UniqueConstraint("user_id", "source", "external_id"),
)

transaction_revisions = Table(
    "transaction_revisions",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    _user_fk(),
    Column("transaction_id", UUID(as_uuid=True), nullable=False),
    Column("kind", Text, nullable=False),
    Column("before", JSONB),
    Column("created_at", TZ, nullable=False),
    Column("undone_at", TZ),
    ForeignKeyConstraint(
        ["transaction_id", "user_id"], ["transactions.id", "transactions.user_id"]
    ),
    CheckConstraint("kind IN ('create', 'edit', 'delete', 'restore', 'split')", name="kind"),
    Index("ix_transaction_revisions_user_id_id", "user_id", "id"),
)

splits = Table(
    "splits",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("transaction_id", UUID(as_uuid=True), nullable=False),
    Column("participant_name", Text, nullable=False),
    Column("share_amount", MONEY, nullable=False),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    ForeignKeyConstraint(
        ["transaction_id", "user_id"], ["transactions.id", "transactions.user_id"]
    ),
    UniqueConstraint("id", "user_id"),
    CheckConstraint("share_amount > 0", name="share_positive"),
    Index("ix_splits_user_id_transaction_id", "user_id", "transaction_id"),
)

# "I always split dinners with Ann": applied to the expenses logged from chat. ``applies_to``
# is a category's name (NULL: any category); ``share`` is the other person's part of the bill.
split_habits = Table(
    "split_habits",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("person", Text, nullable=False),
    Column("applies_to", Text),
    Column("share", Numeric(5, 4), nullable=False, server_default=text("0.5")),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint("share > 0 AND share < 1", name="share_range"),
    Index(
        "uq_split_habits_user_id_lower_person_applies_to",
        "user_id",
        func.lower(text("person")),
        func.coalesce(text("applies_to"), text("''")),
        unique=True,
    ),
)

settlements = Table(
    "settlements",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("split_id", UUID(as_uuid=True), nullable=False),
    Column("income_transaction_id", UUID(as_uuid=True), nullable=False),
    Column("amount", MONEY, nullable=False),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    ForeignKeyConstraint(["split_id", "user_id"], ["splits.id", "splits.user_id"]),
    ForeignKeyConstraint(
        ["income_transaction_id", "user_id"], ["transactions.id", "transactions.user_id"]
    ),
    CheckConstraint("amount > 0", name="amount_positive"),
    Index("ix_settlements_split_id", "split_id"),
)

capability_gaps = Table(
    "capability_gaps",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    _user_fk(),
    Column("request", Text, nullable=False),
    Column("intent", Text, nullable=False),
    Column("channel", Text, nullable=False),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
)

# Inbound events already accepted, so a redelivered one is ignored.
inbound_events = Table(
    "inbound_events",
    metadata,
    Column("channel", Text, primary_key=True),
    Column("event_id", Text, primary_key=True),
    Column("received_at", TZ, nullable=False, server_default=func.now()),
)

invites = Table(
    "invites",
    metadata,
    _uuid_pk(),
    Column("token_hash", Text, nullable=False, unique=True),
    Column("created_by", UUID(as_uuid=True), nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("expires_at", TZ, nullable=False),
    Column("redeemed_at", TZ),
    Column("redeemed_by", UUID(as_uuid=True)),
    ForeignKeyConstraint(["created_by"], ["users.id"]),
    ForeignKeyConstraint(["redeemed_by"], ["users.id"]),
)

# The ways a person signs in (migration 0073): one row each, for Telegram, email or Apple. A
# person can have several. ``subject`` is the provider's own id for them; ``email`` is the
# lower-case address the provider vouched for, if any.
user_identities = Table(
    "user_identities",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")),
    _user_fk(),
    Column("provider", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("email", Text),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    CheckConstraint("provider IN ('telegram', 'email', 'apple')", name="provider"),
    CheckConstraint("email IS NULL OR email = lower(email)", name="email_lower"),
    UniqueConstraint("provider", "subject"),
    Index("ix_user_identities_user_id", "user_id"),
)

web_sessions = Table(
    "web_sessions",
    metadata,
    Column("token_hash", Text, primary_key=True),
    _user_fk(),
    Column("csrf_token", Text, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("expires_at", TZ, nullable=False),
    Column("revoked_at", TZ),
    # How long the session lasts from its last renewal, and whether using it pushes the
    # expiry out again (a short demo session must not).
    Column("renewable", Boolean, nullable=False, server_default=text("true")),
    Column("lifetime_seconds", Integer, nullable=False, server_default=text("7776000")),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    Index("ix_web_sessions_user_id", "user_id"),
)

# One-time sign-in links the bot's /web command sends: a hash, a few minutes to live, spent once.
login_links = Table(
    "login_links",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("token_hash", Text, nullable=False, unique=True),
    Column("created_at", TZ, nullable=False),
    Column("expires_at", TZ, nullable=False),
    Column("used_at", TZ),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    Index("ix_login_links_user_id", "user_id"),
)

# Monthly spending limits in the user's home currency: at most one overall
# budget and one per category.
budgets = Table(
    "budgets",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("category_id", UUID(as_uuid=True)),
    Column("amount", MONEY, nullable=False),
    Column("currency", CURRENCY, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(["category_id", "user_id"], ["categories.id", "categories.user_id"]),
    UniqueConstraint("id", "user_id"),
    CheckConstraint("amount > 0", name="amount_positive"),
    CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
    Index(
        "uq_budgets_user_id_overall",
        "user_id",
        unique=True,
        postgresql_where=text("category_id IS NULL"),
    ),
    Index(
        "uq_budgets_user_id_category_id",
        "user_id",
        "category_id",
        unique=True,
        postgresql_where=text("category_id IS NOT NULL"),
    ),
)

# One row per (budget, month, threshold) reached: the row is the alert's
# idempotency key, so an alert is sent at most once.
budget_alerts = Table(
    "budget_alerts",
    metadata,
    Column("budget_id", UUID(as_uuid=True), primary_key=True),
    Column("period", Date, primary_key=True),
    Column("threshold", SmallInteger, primary_key=True),
    _user_fk(),
    Column("reached_at", TZ, nullable=False),
    ForeignKeyConstraint(
        ["budget_id", "user_id"], ["budgets.id", "budgets.user_id"], ondelete="CASCADE"
    ),
    CheckConstraint("threshold IN (50, 80, 100)", name="threshold"),
)

# A budget's limit for one month only (``period`` is the first of the month), instead of
# the usual limit on ``budgets``. Deleted with its budget.
budget_overrides = Table(
    "budget_overrides",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("budget_id", UUID(as_uuid=True), nullable=False),
    Column("period", Date, nullable=False),
    Column("amount", MONEY, nullable=False),
    Column("currency", CURRENCY, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(
        ["budget_id", "user_id"], ["budgets.id", "budgets.user_id"], ondelete="CASCADE"
    ),
    UniqueConstraint("budget_id", "period"),
    CheckConstraint("amount > 0", name="amount_positive"),
    CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
    CheckConstraint("period = date_trunc('month', period)::date", name="first_of_month"),
    Index("ix_budget_overrides_user_id_period", "user_id", "period"),
)

# Bills to remember (never paid by the app). Amount and currency are both set or
# both empty.
bills = Table(
    "bills",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("name", Text, nullable=False),
    Column("amount", MONEY),
    Column("currency", CURRENCY),
    Column("cadence", Text, nullable=False),
    Column("anchor", Date, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("archived_at", TZ),
    Column("spending", Boolean, nullable=False, server_default=text("true")),
    # A scheduled move: the wallet the money goes to (never for spending).
    Column("wallet_id", UUID(as_uuid=True)),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(["wallet_id", "user_id"], ["wallets.id", "wallets.user_id"]),
    UniqueConstraint("id", "user_id"),
    CheckConstraint("cadence IN ('once', 'weekly', 'monthly', 'yearly')", name="cadence"),
    CheckConstraint("wallet_id IS NULL OR NOT spending", name="wallet_not_spending"),
    CheckConstraint("(amount IS NULL) = (currency IS NULL)", name="amount_with_currency"),
    CheckConstraint("amount IS NULL OR amount > 0", name="amount_positive"),
    Index("ix_bills_user_id", "user_id"),
)

# A due date of a bill, stored once it's reminded, snoozed or paid.
bill_occurrences = Table(
    "bill_occurrences",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("bill_id", UUID(as_uuid=True), nullable=False),
    Column("due", Date, nullable=False),
    Column("paid_at", TZ),
    Column("snoozed_until", TZ),
    Column("reminded_offset", SmallInteger),
    Column("skipped_at", TZ),
    ForeignKeyConstraint(["bill_id", "user_id"], ["bills.id", "bills.user_id"], ondelete="CASCADE"),
    UniqueConstraint("bill_id", "due"),
    CheckConstraint("reminded_offset IN (7, 3, 1)", name="reminded_offset"),
    CheckConstraint("paid_at IS NULL OR skipped_at IS NULL", name="not_paid_and_skipped"),
)

# When the user is paid, who pays them, and their usual (confirmed) salary. One per user.
salary_schedules = Table(
    "salary_schedules",
    metadata,
    Column("user_id", UUID(as_uuid=True), primary_key=True),
    Column("rule", Text, nullable=False),
    Column("day", SmallInteger),
    Column("anchor", Date),
    Column("amount", MONEY),
    Column("currency", CURRENCY),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    Column("payer", Text),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint("rule IN ('monthly_day', 'last_weekday', 'biweekly')", name="rule"),
    CheckConstraint("payer IS NULL OR length(payer) BETWEEN 1 AND 80", name="payer_length"),
    CheckConstraint("(rule = 'monthly_day') = (day IS NOT NULL)", name="day_for_monthly"),
    CheckConstraint("day IS NULL OR day BETWEEN 1 AND 31", name="day_range"),
    CheckConstraint("(rule = 'biweekly') = (anchor IS NOT NULL)", name="anchor_for_biweekly"),
    CheckConstraint("(amount IS NULL) = (currency IS NULL)", name="amount_with_currency"),
    CheckConstraint("amount IS NULL OR amount > 0", name="amount_positive"),
)

# Recurring payments: proposed from the ledger, tracked once the user agrees.
# One row per merchant and currency, whatever its status, so a proposal the user
# turned down isn't made again.
subscriptions = Table(
    "subscriptions",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("key", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("cadence", Text, nullable=False),
    Column("amount", MONEY, nullable=False),
    Column("currency", CURRENCY, nullable=False),
    Column("last_charged_on", Date, nullable=False),
    Column("status", Text, nullable=False),
    Column("previous_amount", MONEY),
    Column("price_changed_on", Date),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    UniqueConstraint("user_id", "key", "currency"),
    CheckConstraint("cadence IN ('weekly', 'monthly', 'yearly')", name="cadence"),
    CheckConstraint("status IN ('proposed', 'active', 'dismissed')", name="status"),
    CheckConstraint("amount > 0", name="amount_positive"),
)

# How often each user hears about their transactions. No row means the default
# (an end-of-day summary), not yet started.
notification_settings = Table(
    "notification_settings",
    metadata,
    Column("user_id", UUID(as_uuid=True), primary_key=True),
    Column("frequency", Text, nullable=False),
    Column("notified_until", TZ),
    Column("daily_at", Time),  # when the daily summary goes, local time; NULL is 21:00
    Column("updated_at", TZ, nullable=False),
    # Quiet hours (local time; equal means none), how big a move in a day is a big move
    # (%), and whether the morning summary of the US market is on (migration 0050).
    Column("quiet_start", Time, nullable=False, server_default=text("'23:00:00'")),
    Column("quiet_end", Time, nullable=False, server_default=text("'08:00:00'")),
    Column("move_alert_percent", Numeric(4, 1), nullable=False, server_default=text("5")),
    Column("market_summary", Boolean, nullable=False, server_default=text("true")),
    # Messages a day before the rest wait for a digest (migration 0053).
    Column("daily_cap", SmallInteger, nullable=False, server_default=text("6")),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint(
        "frequency IN ('instant', 'hourly', 'thrice_daily', 'daily', 'off')", name="frequency"
    ),
    CheckConstraint("move_alert_percent BETWEEN 1 AND 20", name="move_alert_percent"),
    CheckConstraint("daily_cap BETWEEN 3 AND 20", name="daily_cap"),
)

# How the user wants Nexus to talk (migration 0058): a preset, three dials and a short note
# of their own. No row means the default voice. See nexus.domain.voice.
voice_settings = Table(
    "voice_settings",
    metadata,
    Column("user_id", UUID(as_uuid=True), primary_key=True),
    Column("preset", Text, nullable=False),
    Column("emoji", Text, nullable=False),
    Column("length", Text, nullable=False),
    Column("humour", Text, nullable=False),
    Column("note", Text),
    Column("updated_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    CheckConstraint("preset IN ('default', 'chill', 'direct', 'hype', 'cheeky')", name="preset"),
    CheckConstraint("emoji IN ('none', 'some', 'lots')", name="emoji"),
    CheckConstraint("length IN ('short', 'normal', 'detailed')", name="length"),
    CheckConstraint("humour IN ('off', 'light', 'playful')", name="humour"),
    CheckConstraint("note IS NULL OR char_length(note) BETWEEN 1 AND 200", name="note_length"),
)

# Telegram messages kept 30 days (sent, held, digested, dropped); see
# nexus.domain.notifications (migration 0053).
notifications = Table(
    "notifications",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("kind", Text, nullable=False),
    Column("level", Text, nullable=False),
    Column("text", Text, nullable=False),
    Column("link", Text),
    Column("has_buttons", Boolean, nullable=False, server_default=text("false")),
    Column("created_at", TZ, nullable=False),
    Column("status", Text, nullable=False),
    Column("sent_at", TZ),
    Column("held_until", TZ),
    Column("digest_id", UUID(as_uuid=True)),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    CheckConstraint("level IN ('urgent', 'now', 'digest')", name="level"),
    CheckConstraint("status IN ('sent', 'held', 'digested', 'dropped')", name="status"),
    Index("ix_notifications_user_id_created_at", "user_id", "created_at"),
)

# What Nexus remembers about a user, from their own words (see nexus.domain.memory).
memories = Table(
    "memories",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("kind", Text, nullable=False),
    Column("text", Text, nullable=False),
    Column("happened_on", Date),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    Column("subjects", JSONB(none_as_null=True)),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint("kind IN ('fact', 'preference', 'episode')", name="kind"),
    CheckConstraint("length(text) BETWEEN 1 AND 300", name="text_length"),
    Index("ix_memories_user_id_updated_at", "user_id", "updated_at"),
)

# The chat as the user saw it (web or Telegram, no notifications), kept to show again: the
# newest CHAT_KEEP lines per user. views: a Nexus reply's [{kind, params, focus}], no figures.
chat_log = Table(
    "chat_log",
    metadata,
    # In the order said: two lines can share a timestamp.
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    _user_fk(),
    Column("role", Text, nullable=False),
    Column("text", Text, nullable=False),
    Column("channel", Text),
    Column("created_at", TZ, nullable=False),
    Column("views", JSONB(none_as_null=True)),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    CheckConstraint("role IN ('user', 'nexus')", name="role"),
    CheckConstraint("length(text) BETWEEN 1 AND 4000", name="text_length"),
    Index("ix_chat_log_user_id_id", "user_id", "id"),
)

# What a user holds: one row per stock, with the quantity and average cost per share.
holdings = Table(
    "holdings",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("symbol", Text, nullable=False),
    Column("quantity", Numeric(24, 8), nullable=False),
    Column("average_cost", MONEY, nullable=False),
    Column("currency", CURRENCY, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    UniqueConstraint("user_id", "symbol"),
    CheckConstraint("quantity > 0", name="quantity_positive"),
    CheckConstraint("average_cost >= 0", name="cost_not_negative"),
)

# Positions read from a broker screenshot, waiting for the user to save or drop them.
holding_drafts = Table(
    "holding_drafts",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("positions", JSONB, nullable=False),
    Column("status", Text, nullable=False),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint("status IN ('waiting', 'saved', 'discarded')", name="status"),
    Index("ix_holding_drafts_user_id_created_at", "user_id", "created_at"),
)

# Daily prices, shared by every user: market data, not anyone's own. A stock is
# fetched while someone holds it.
market_bars = Table(
    "market_bars",
    metadata,
    Column("symbol", Text, nullable=False),
    Column("day", Date, nullable=False),
    Column("open", Numeric(19, 6), nullable=False),
    Column("high", Numeric(19, 6), nullable=False),
    Column("low", Numeric(19, 6), nullable=False),
    Column("close", Numeric(19, 6), nullable=False),
    Column("adj_close", Numeric(19, 6), nullable=False),
    Column("volume", BigInteger, nullable=False),
    # The dividend per share going ex that day (migration 0031).
    Column("div_cash", Numeric(19, 6), nullable=False, server_default=text("0")),
    PrimaryKeyConstraint("symbol", "day"),
)

# The latest quote per stock, shared by every user: market data, not anyone's own.
# Overwritten by each fetch (migration 0049).
market_quotes = Table(
    "market_quotes",
    metadata,
    Column("symbol", Text, primary_key=True),
    Column("price", Numeric(19, 4), nullable=False),
    Column("prev_close", Numeric(19, 4), nullable=False),
    Column("high", Numeric(19, 4)),
    Column("low", Numeric(19, 4)),
    Column("open", Numeric(19, 4)),
    Column("quoted_at", TZ, nullable=False),  # when it was traded
    Column("fetched_at", TZ, nullable=False),
)

# An alert about a stock during the US session, kept once per user, stock, kind and
# trading day (New York date). Sent at once, or held unsent for the morning summary
# (migration 0050).
market_alerts = Table(
    "market_alerts",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("symbol", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("day", Date, nullable=False),
    Column("text", Text, nullable=False),
    Column("urgent", Boolean, nullable=False, server_default=text("false")),
    Column("created_at", TZ, nullable=False),
    Column("sent_at", TZ),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    UniqueConstraint("user_id", "symbol", "kind", "day"),
    CheckConstraint("kind IN ('plan_entry', 'plan_stop', 'plan_target', 'big_move')", name="kind"),
    Index("ix_market_alerts_user_id_day", "user_id", "day"),
)

# Trades the user told Nexus about, buy or sell (migration 0031).
trades = Table(
    "trades",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("symbol", Text, nullable=False),
    Column("side", Text, nullable=False),
    Column("quantity", Numeric(24, 8), nullable=False),
    Column("price", MONEY),
    Column("currency", CURRENCY, nullable=False),
    Column("traded_on", Date, nullable=False),
    Column("realised", Numeric(19, 4)),  # a sale's gain or loss, in ``currency``
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint("side IN ('buy', 'sell')", name="side"),
    CheckConstraint("quantity > 0", name="quantity_positive"),
    Index("ix_trades_user_id_traded_on", "user_id", "traded_on"),
)

# Dividends on shares the user held when they went ex (0031).
dividends = Table(
    "dividends",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("symbol", Text, nullable=False),
    Column("ex_date", Date, nullable=False),
    Column("per_share", Numeric(19, 6), nullable=False),
    Column("currency", CURRENCY, nullable=False),
    Column("shares", Numeric(24, 8), nullable=False),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    UniqueConstraint("user_id", "symbol", "ex_date"),
    CheckConstraint("per_share > 0", name="per_share_positive"),
    CheckConstraint("shares > 0", name="shares_positive"),
)

# When each stock's prices were last fetched, and whether the provider knows it.
market_symbols = Table(
    "market_symbols",
    metadata,
    Column("symbol", Text, primary_key=True),
    Column("fetched_at", TZ, nullable=False),
    Column("known", Boolean, nullable=False),
    # Its full history was fetched with dividends (0031); until then the next
    # refresh fetches all of it again, once.
    Column("dividends", Boolean, nullable=False, server_default=text("false")),
)

# Stocks a user follows without holding them.
watchlist = Table(
    "watchlist",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("symbol", Text, nullable=False),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    UniqueConstraint("user_id", "symbol"),
)

# News per stock, shared by every user, kept for a month. Someone else's text.
market_news = Table(
    "market_news",
    metadata,
    Column("symbol", Text, nullable=False),
    Column("external_id", Text, nullable=False),
    Column("headline", Text, nullable=False),
    Column("source", Text, nullable=False),
    Column("url", Text, nullable=False),
    Column("summary", Text, nullable=False),
    Column("published_at", TZ, nullable=False),
    PrimaryKeyConstraint("symbol", "external_id"),
    Index("ix_market_news_symbol_published_at", "symbol", "published_at"),
)

# Upcoming earnings dates per stock, shared by every user.
market_earnings = Table(
    "market_earnings",
    metadata,
    Column("symbol", Text, nullable=False),
    Column("day", Date, nullable=False),
    Column("timing", Text),
    PrimaryKeyConstraint("symbol", "day"),
)

# When each stock's news and earnings dates were last fetched.
news_fetches = Table(
    "news_fetches",
    metadata,
    Column("symbol", Text, primary_key=True),
    Column("fetched_at", TZ, nullable=False),
)

# A research plan for one stock: its numbers (worked out in code) and the
# analysts' write-up, kept so it can be scored when it ends (M13d).
plans = Table(
    "plans",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("run_id", UUID(as_uuid=True)),
    Column("symbol", Text, nullable=False),
    Column("verdict", Text, nullable=False),
    Column("as_of", Date, nullable=False),
    Column("valid_until", Date, nullable=False),
    Column("close", Numeric(19, 4), nullable=False),
    Column("entry_low", Numeric(19, 4)),
    Column("entry_high", Numeric(19, 4)),
    Column("stop", Numeric(19, 4)),
    Column("body", JSONB, nullable=False),
    Column("status", Text, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("closed_at", TZ),
    # Following it after each close (M13d).
    Column("entered_on", Date),
    Column("checked_through", Date),
    Column("outcome_price", Numeric(19, 4)),
    Column("outcome_day", Date),
    Column("result_percent", Numeric(9, 1)),
    Column("alerts", Boolean, nullable=False, server_default=text("true")),
    # Keeping it fresh (0051): refreshed by itself when it goes stale; the plan this one
    # replaced; when it was last sent for an automatic refresh; and the price it was
    # written with (a live quote, a provisional close or a close).
    Column("keep_fresh", Boolean, nullable=False, server_default=text("false")),
    Column("refreshed_from", UUID(as_uuid=True)),
    Column("last_refresh_check", TZ),
    Column("price", Numeric(19, 4)),
    Column("price_at", TZ),
    Column("price_kind", Text),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(
        ["refreshed_from", "user_id"],
        ["plans.id", "plans.user_id"],
        ondelete="SET NULL (refreshed_from)",
    ),
    UniqueConstraint("id", "user_id"),
    CheckConstraint(
        "status IN ('open', 'target', 'stopped', 'expired', 'refreshed')", name="status"
    ),
    Index("ix_plans_user_id_created_at", "user_id", "created_at"),
    Index("ix_plans_status", "status"),
)

# A department's long piece of work (a research plan, a trip), saved step by step.
department_runs = Table(
    "department_runs",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("department", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("task", JSONB, nullable=False),
    Column("outputs", JSONB, nullable=False),
    Column("steps_done", Integer, nullable=False),
    Column("steps_total", Integer, nullable=False),
    Column("progress", Text, nullable=False),
    Column("spent", MONEY, nullable=False),
    Column("result", JSONB),
    Column("error", Text),
    Column("chat_id", BigInteger),
    Column("message_id", BigInteger),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    Column("finished_at", TZ),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint(
        "status IN ('queued', 'running', 'done', 'failed', 'cancelled')", name="status"
    ),
    Index("ix_department_runs_user_id_created_at", "user_id", "created_at"),
)

# Two transactions the user said aren't the same payment, so they're never flagged
# as a possible duplicate again. The pair is stored in a fixed order.
duplicate_dismissals = Table(
    "duplicate_dismissals",
    metadata,
    _user_fk(),
    Column("first_id", UUID(as_uuid=True), nullable=False),
    Column("second_id", UUID(as_uuid=True), nullable=False),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    PrimaryKeyConstraint("user_id", "first_id", "second_id"),
    CheckConstraint("first_id < second_id", name="ordered"),
)

# A bank's CSV layout the user saved, found again by its header row.
statement_mappings = Table(
    "statement_mappings",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("name", Text, nullable=False),
    Column("header_key", Text, nullable=False),
    Column("mapping", JSONB, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    UniqueConstraint("user_id", "header_key"),
    CheckConstraint("length(name) BETWEEN 1 AND 60", name="name_length"),
)

# One confirmed statement import, so it can be listed and undone as a whole.
statement_imports = Table(
    "statement_imports",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("file_name", Text, nullable=False),
    Column("transaction_ids", JSONB, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("undone_at", TZ),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    Index("ix_statement_imports_user_id_created_at", "user_id", "created_at"),
)

# Background work. A job is claimed atomically (FOR UPDATE SKIP LOCKED) and
# every job has a unique dedupe key, so none runs twice.
jobs = Table(
    "jobs",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("kind", Text, nullable=False),
    Column("dedupe_key", Text, nullable=False, unique=True),
    Column("payload", JSONB, nullable=False),
    Column("run_at", TZ, nullable=False),
    Column("status", Text, nullable=False),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    Column("locked_until", TZ),
    Column("last_error", Text),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    Column("finished_at", TZ),
    CheckConstraint("status IN ('pending', 'running', 'done', 'failed')", name="status"),
    Index("ix_jobs_status_run_at", "status", "run_at"),
)

# A mailbox the user connected. The refresh token is stored encrypted only.
email_connections = Table(
    "email_connections",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("provider", Text, nullable=False),
    Column("address", Text, nullable=False),
    Column("token", LargeBinary, nullable=False),
    Column("status", Text, nullable=False),
    Column("synced_until", TZ),
    Column("last_error", Text),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    # Forwarding addresses only: when mail last arrived, and when we last said
    # it had gone quiet.
    Column("last_received_at", TZ),
    Column("nudged_at", TZ),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    UniqueConstraint("id", "user_id"),
    UniqueConstraint("user_id", "provider", "address"),
    CheckConstraint("provider IN ('gmail', 'forward')", name="provider"),
    CheckConstraint("status IN ('active', 'broken')", name="status"),
)

# Every email a sweep looked at and what became of it: sender, subject and
# outcome, never the body. Unique per mailbox message, so none is read twice.
inbound_emails = Table(
    "inbound_emails",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("connection_id", UUID(as_uuid=True), nullable=False),
    Column("provider_message_id", Text, nullable=False),
    Column("received_at", TZ, nullable=False),
    Column("sender", Text, nullable=False),
    Column("subject", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("reason", Text),
    Column("draft", JSONB),
    Column("transaction_id", UUID(as_uuid=True)),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(
        ["connection_id", "user_id"],
        ["email_connections.id", "email_connections.user_id"],
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(
        ["transaction_id", "user_id"], ["transactions.id", "transactions.user_id"]
    ),
    UniqueConstraint("connection_id", "provider_message_id"),
    CheckConstraint(
        "status IN ('pending', 'logged', 'skipped', 'not_receipt', 'no_amount', "
        "'duplicate', 'failed')",
        name="status",
    ),
    Index("ix_inbound_emails_user_id_received_at", "user_id", "received_at"),
)

# One-time links that start connecting a mailbox, outside the web session (a
# Telegram button opens the system browser). Stored only as a hash.
email_links = Table(
    "email_links",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("token_hash", Text, nullable=False, unique=True),
    Column("expires_at", TZ, nullable=False),
    Column("used_at", TZ),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
)

# A trip (M11a): dates, a budget and set-aside in the home currency, and who's going.
# A famous view of a place in a season, from Wikimedia Commons, shared by every trip
# there; or the note that none was found ("none"), so it isn't looked for again soon.
destination_photos = Table(
    "destination_photos",
    metadata,
    _uuid_pk(),
    Column("place_key", Text, nullable=False),
    Column("season", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("latitude", Numeric(8, 5)),
    Column("spot", Text),
    Column("author", Text),
    Column("licence", Text),
    Column("licence_url", Text),
    Column("page", Text),
    Column("mime", Text),
    Column("data", LargeBinary),
    Column("created_at", TZ, nullable=False),
    # 0 is the photo chosen; 1 and up are the runners-up a trip can switch to (0034).
    Column("rank", SmallInteger, nullable=False, server_default=text("0")),
    UniqueConstraint("place_key", "season", "rank"),
    CheckConstraint("rank BETWEEN 0 AND 9", name="rank_range"),
    CheckConstraint("season IN ('spring', 'summer', 'autumn', 'winter', 'any')", name="season"),
    CheckConstraint("status IN ('ready', 'none')", name="status"),
    CheckConstraint(
        "status = 'none' OR (data IS NOT NULL AND mime IS NOT NULL AND author IS NOT NULL "
        "AND licence IS NOT NULL)",
        name="ready_has_photo",
    ),
)

trips = Table(
    "trips",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("destination", Text, nullable=False),
    Column("start_on", Date, nullable=False),
    Column("end_on", Date, nullable=False),
    Column("currency", CURRENCY, nullable=False),
    Column("home_currency", CURRENCY, nullable=False),
    Column("budget", MONEY),
    Column("set_aside", MONEY),
    Column("companions", JSONB, nullable=False),
    Column("planned", JSONB, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    Column("notes", Text),  # the user's own: what to pack, who to meet (M11 follow-up)
    # A label per day, {"2026-12-12": "Busan"} (migration 0030).
    Column("day_labels", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    # Its header photo, and when one was last looked for (migration 0033).
    Column("photo_id", UUID(as_uuid=True)),
    Column("photo_tried_at", TZ),
    # The user chose to show no photo; and their packing list, [{"text", "done"}] (0034).
    Column("photo_off", Boolean, nullable=False, server_default=text("false")),
    Column("packing", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    # How it gets about (public transport or a hire car), and the way picked for each
    # hop between two entries, {"<from>:<to>": "drive"} (migration 0038).
    Column("getting_around", Text, nullable=False, server_default=text("'transit'")),
    Column("hop_modes", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    # The stops the user set, [{"name", "start", "end"}]; empty follows the hotels (0044).
    Column("stops", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    # Whether its costs are split evenly with the travellers, and the expenses the user
    # marked "just mine" so they aren't offered again (transaction ids) (0045).
    Column("split_evenly", Boolean, nullable=False, server_default=text("true")),
    Column("not_split", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    # Where the last Telegram summary of other people's changes stopped (0047).
    Column("activity_digest_at", TZ),
    # The Prep tab: to-dos, [{"id", "text", "due", "done"}], and the keys of the
    # suggestions the user said aren't needed (0048).
    Column("todos", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("prep_dismissed", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("watch_amount", MONEY),
    Column("watch_ceiling", MONEY),
    CheckConstraint(
        "(watch_amount IS NULL AND watch_ceiling IS NULL) OR "
        "(watch_amount IS NOT NULL AND watch_ceiling IS NOT NULL "
        "AND watch_amount > 0 AND watch_ceiling > 0)",
        name="rate_watch",
    ),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(["photo_id"], ["destination_photos.id"], ondelete="SET NULL"),
    UniqueConstraint("id", "user_id"),
    CheckConstraint("end_on >= start_on", name="dates"),
    CheckConstraint("budget IS NULL OR budget > 0", name="budget_positive"),
    CheckConstraint("set_aside IS NULL OR set_aside > 0", name="set_aside_positive"),
    CheckConstraint("getting_around IN ('transit', 'car')", name="getting_around_known"),
    Index("ix_trips_user_id_start_on", "user_id", "start_on"),
)

# A trip's read-only link for the people going: anyone with the token sees its plan
# (days, times, places), never its money, references or notes (migration 0036).
trip_shares = Table(
    "trip_shares",
    metadata,
    Column("trip_id", UUID(as_uuid=True), nullable=False),
    _user_fk(),
    Column("token", Text, nullable=False),
    Column("created_at", TZ, nullable=False),
    # Whether the link shows flights, stays and tickets (migration 0045).
    Column("show_bookings", Boolean, nullable=False, server_default=text("true")),
    PrimaryKeyConstraint("trip_id"),
    UniqueConstraint("token"),
    ForeignKeyConstraint(["trip_id", "user_id"], ["trips.id", "trips.user_id"], ondelete="CASCADE"),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
)

# A person who can edit a trip's plan beside its owner. The owner's money on the trip
# stays the owner's: members never see or change it (migration 0046).
trip_members = Table(
    "trip_members",
    metadata,
    _uuid_pk(),
    Column("trip_id", UUID(as_uuid=True), nullable=False),
    Column("owner_id", UUID(as_uuid=True), nullable=False),
    Column("member_id", UUID(as_uuid=True), nullable=False),
    Column("added_at", TZ, nullable=False),
    Column("added_by_invite", UUID(as_uuid=True)),
    ForeignKeyConstraint(
        ["trip_id", "owner_id"], ["trips.id", "trips.user_id"], ondelete="CASCADE"
    ),
    ForeignKeyConstraint(["member_id"], ["users.id"]),
    ForeignKeyConstraint(["added_by_invite"], ["trip_invites.id"], ondelete="SET NULL"),
    UniqueConstraint("trip_id", "member_id"),
    CheckConstraint("member_id <> owner_id", name="member_not_owner"),
    Index("ix_trip_members_member_id", "member_id"),
)

# A single-use link for joining a trip, kept only as a hash like every token. It
# expires after 7 days; ``may_create_guest`` says whether someone with no account may
# be given a guest one (only when the app's owner made it) (migration 0046).
trip_invites = Table(
    "trip_invites",
    metadata,
    _uuid_pk(),
    Column("token_hash", Text, nullable=False, unique=True),
    Column("trip_id", UUID(as_uuid=True), nullable=False),
    Column("owner_id", UUID(as_uuid=True), nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("expires_at", TZ, nullable=False),
    Column("may_create_guest", Boolean, nullable=False, server_default=text("false")),
    Column("redeemed_at", TZ),
    Column("redeemed_by", UUID(as_uuid=True)),
    Column("revoked_at", TZ),
    ForeignKeyConstraint(
        ["trip_id", "owner_id"], ["trips.id", "trips.user_id"], ondelete="CASCADE"
    ),
    ForeignKeyConstraint(["redeemed_by"], ["users.id"]),
    Index("ix_trip_invites_trip_id", "trip_id"),
)

# What the people on a shared trip changed in its plan, in a few words ("added Dinner
# at Sushi Ten"), newest first. Never money (migration 0046).
trip_activity = Table(
    "trip_activity",
    metadata,
    _uuid_pk(),
    Column("trip_id", UUID(as_uuid=True), nullable=False),
    Column("owner_id", UUID(as_uuid=True), nullable=False),
    Column("actor_id", UUID(as_uuid=True), nullable=False),
    Column("summary", Text, nullable=False),
    Column("at", TZ, nullable=False),
    ForeignKeyConstraint(
        ["trip_id", "owner_id"], ["trips.id", "trips.user_id"], ondelete="CASCADE"
    ),
    ForeignKeyConstraint(["actor_id"], ["users.id"]),
    CheckConstraint("char_length(summary) BETWEEN 1 AND 200", name="summary_length"),
    Index("ix_trip_activity_trip_id_at", "trip_id", text("at DESC")),
)

# Something a fellow traveller paid for the trip that the user shares in ("Alex paid
# S$460 for the ryokan"). The user's share is what they owe that person; nothing is
# in the ledger until they settle up (migration 0045).
trip_paid_by_others = Table(
    "trip_paid_by_others",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("trip_id", UUID(as_uuid=True), nullable=False),
    Column("person", Text, nullable=False),
    Column("amount", MONEY, nullable=False),
    Column("currency", CURRENCY, nullable=False),
    Column("note", Text),
    Column("paid_on", Date, nullable=False),
    # The other travellers sharing it besides the payer and the user, by name.
    Column("split_with", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("settled_at", TZ),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["trip_id", "user_id"], ["trips.id", "trips.user_id"], ondelete="CASCADE"),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint("amount > 0", name="amount_positive"),
    Index("ix_trip_paid_by_others_user_id_trip_id", "user_id", "trip_id"),
)

# An expense added to a trip by hand (included), or taken off one its dates and
# currency would have put it on (excluded).
trip_links = Table(
    "trip_links",
    metadata,
    _user_fk(),
    Column("trip_id", UUID(as_uuid=True), nullable=False),
    Column("transaction_id", UUID(as_uuid=True), nullable=False),
    Column("included", Boolean, nullable=False),
    Column("created_at", TZ, nullable=False),
    PrimaryKeyConstraint("trip_id", "transaction_id"),
    ForeignKeyConstraint(["trip_id", "user_id"], ["trips.id", "trips.user_id"], ondelete="CASCADE"),
    ForeignKeyConstraint(
        ["transaction_id", "user_id"], ["transactions.id", "transactions.user_id"]
    ),
    Index("ix_trip_links_user_id_transaction_id", "user_id", "transaction_id"),
)


# Cover and documents on a trip's Prep tab: travel insurance, a visa, other documents. The
# reference is the user's own (never a card or passport number); the cost is the owner's
# money, counted with the trip's bookings until it is logged as an expense (0048).
trip_covers = Table(
    "trip_covers",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("trip_id", UUID(as_uuid=True), nullable=False),
    Column("kind", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("reference", Text),
    Column("phone", Text),
    Column("starts", Date),
    Column("ends", Date),
    Column("cost_amount", MONEY),
    Column("cost_currency", CURRENCY),
    Column("logged_transaction_id", UUID(as_uuid=True)),
    Column("note", Text),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    ForeignKeyConstraint(["trip_id", "user_id"], ["trips.id", "trips.user_id"], ondelete="CASCADE"),
    ForeignKeyConstraint(["logged_transaction_id"], ["transactions.id"], ondelete="SET NULL"),
    CheckConstraint("kind IN ('insurance', 'visa', 'document', 'other')", name="kind"),
    CheckConstraint("char_length(name) BETWEEN 1 AND 80", name="name_length"),
    CheckConstraint("reference IS NULL OR char_length(reference) <= 60", name="reference_length"),
    CheckConstraint("phone IS NULL OR char_length(phone) <= 30", name="phone_length"),
    CheckConstraint("note IS NULL OR char_length(note) <= 200", name="note_length"),
    CheckConstraint("starts IS NULL OR ends IS NULL OR ends >= starts", name="dates"),
    CheckConstraint("cost_amount IS NULL OR cost_amount > 0", name="cost_positive"),
    CheckConstraint("(cost_amount IS NULL) = (cost_currency IS NULL)", name="cost"),
    Index("ix_trip_covers_user_id_trip_id", "user_id", "trip_id"),
)

# A flight, hotel or train booking read from email (M11b), or an itinerary entry the
# user added by hand (no email_id), including plans. Only what's needed to travel;
# references and personal numbers are never stored.
trip_bookings = Table(
    "trip_bookings",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("trip_id", UUID(as_uuid=True)),
    Column("email_id", UUID(as_uuid=True)),
    Column("kind", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("start_on", Date),  # None: a place to visit without a day yet (0030)
    Column("end_on", Date),
    Column("details", JSONB, nullable=False),
    Column("amount", MONEY),
    Column("currency", CURRENCY),
    Column("transaction_id", UUID(as_uuid=True)),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(["trip_id", "user_id"], ["trips.id", "trips.user_id"]),
    ForeignKeyConstraint(
        ["transaction_id", "user_id"], ["transactions.id", "transactions.user_id"]
    ),
    UniqueConstraint("user_id", "email_id"),
    CheckConstraint("kind IN ('flight', 'hotel', 'rail', 'activity')", name="kind"),
    CheckConstraint("(amount IS NULL) = (currency IS NULL)", name="cost"),
    Index("ix_trip_bookings_user_id_start_on", "user_id", "start_on"),
)

# Itinerary changes made from chat, kept so Undo can reverse them (migration 0054). The
# booking has no foreign key: it may have been deleted since. ``seq`` orders changes
# made at the same instant.
trip_changes = Table(
    "trip_changes",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("trip_id", UUID(as_uuid=True), nullable=False),
    Column("booking_id", UUID(as_uuid=True), nullable=False),
    Column("kind", Text, nullable=False),
    Column("before", JSONB),
    Column("after", JSONB),
    Column("batch", UUID(as_uuid=True)),
    Column("created_at", TZ, nullable=False),
    Column("undone_at", TZ),
    Column("seq", BigInteger, Identity(), nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    ForeignKeyConstraint(["trip_id"], ["trips.id"], ondelete="CASCADE"),
    CheckConstraint("kind IN ('add', 'remove', 'change')", name="kind"),
    Index("ix_trip_changes_user_id_created_at", "user_id", text("created_at DESC")),
)

# Travel reminders already sent (passport, check-in, hotel address), once each.
trip_reminders = Table(
    "trip_reminders",
    metadata,
    _user_fk(),
    Column("key", Text, nullable=False),
    Column("sent_at", TZ, nullable=False),
    PrimaryKeyConstraint("user_id", "key"),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
)


# Reference exchange rates already looked up, one per (base, quote, day asked for):
# a past day's rate never changes, so it's fetched once (migration 0035).
fx_rates = Table(
    "fx_rates",
    metadata,
    Column("base", String(3), nullable=False),
    Column("quote", String(3), nullable=False),
    Column("day", Date, nullable=False),
    Column("value", Numeric(24, 10), nullable=False),
    # The day the rate was published: the day asked for, or the business day before.
    Column("effective", Date, nullable=False),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    PrimaryKeyConstraint("base", "quote", "day"),
    CheckConstraint("value > 0", name="value_positive"),
    CheckConstraint("effective <= day", name="effective_not_later"),
)

# Web search answers already fetched, shared by all users: public pages, keyed by a
# hash of the provider and question, never anyone's own data (migration 0037).
web_cache = Table(
    "web_cache",
    metadata,
    Column("key", String(64), nullable=False),
    Column("body", JSONB, nullable=False),
    Column("expires_at", TZ, nullable=False),
    PrimaryKeyConstraint("key"),
    Index("ix_web_cache_expires_at", "expires_at"),
)

# Answers from outside services (travel times, weather) kept for as long as the in-memory
# caches keep them, so a deploy doesn't empty them. Shared by all users: the key is a hash
# of what was asked (coordinates, dates, a way of travelling), never a user or a name, and
# the value is only the answer (migration 0060).
external_cache = Table(
    "external_cache",
    metadata,
    Column("key", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("value", JSONB, nullable=False),
    Column("expires_at", TZ, nullable=False),
    PrimaryKeyConstraint("key"),
    Index("ix_external_cache_expires_at", "expires_at"),
)

# Search credits used each month by each product (travel, investment, general), so the
# free tier is shared out and never overrun, across restarts (migration 0037).
web_credits = Table(
    "web_credits",
    metadata,
    Column("month", Date, nullable=False),
    Column("product", String(20), nullable=False),
    Column("credits", Integer, nullable=False),
    PrimaryKeyConstraint("month", "product"),
    CheckConstraint("credits >= 0", name="credits_not_negative"),
)

# How many live fare and price searches (SerpApi) each user made each day, for the daily limit
# per user: a count, never what was searched for. The app-wide monthly count is a
# ``web_credits`` row for the product ``serpapi`` (migration 0070).
serp_searches = Table(
    "serp_searches",
    metadata,
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("day", Date, nullable=False),
    Column("searches", Integer, nullable=False, server_default=text("0")),
    PrimaryKeyConstraint("user_id", "day"),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    CheckConstraint("searches >= 0", name="not_negative"),
)

# What the app did and how it went, for finding failures and slow spots: kinds,
# names, timings, status codes and error types, and a keyed hash for the user. Never
# what anyone said, wrote or spent. Kept 30 days (migration 0040).
ops_events = Table(
    "ops_events",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("at", TZ, nullable=False),
    Column("kind", String(16), nullable=False),
    Column("name", String(120), nullable=False),
    Column("ok", Boolean, nullable=False),
    Column("ms", Integer),
    Column("trace", String(32)),
    Column("user_ref", String(16)),
    Column("channel", String(16)),
    Column("detail", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Index("ix_ops_events_at", "at"),
    Index("ix_ops_events_kind_at", "kind", "at"),
)

# What the AI models cost, counted by day (UTC), user, feature and model: calls, tokens and US
# dollars, never what was asked or answered (migration 0059). ``user_id`` is NULL for work
# done for no one in particular; the unique index treats all of those as one user. Kept 13
# months. See nexus.application.costs.
NO_USER_ID = "'00000000-0000-0000-0000-000000000000'::uuid"
model_costs = Table(
    "model_costs",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("day", Date, nullable=False),
    Column("user_id", UUID(as_uuid=True)),
    Column("feature", Text, nullable=False),
    Column("model", Text, nullable=False),
    Column("calls", Integer, nullable=False, server_default=text("0")),
    Column("input_tokens", BigInteger, nullable=False, server_default=text("0")),
    Column("output_tokens", BigInteger, nullable=False, server_default=text("0")),
    Column("cost_usd", Numeric(14, 6), nullable=False, server_default=text("0")),
    Column("cached_tokens", BigInteger, nullable=False, server_default=text("0")),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    CheckConstraint(
        "calls >= 0 AND input_tokens >= 0 AND output_tokens >= 0 AND cost_usd >= 0",
        name="not_negative",
    ),
    Index(
        "uq_model_costs_day_user_feature_model",
        "day",
        func.coalesce(text("user_id"), text(NO_USER_ID)),
        "feature",
        "model",
        unique=True,
    ),
    Index("ix_model_costs_user_id", "user_id"),
)

# The public demo's spend and starts (migration 0063). A demo's model costs go with its user
# when it is erased, so they are first added here, without the user: the day's demo spend is
# these rows plus the live demos' own. Neither holds anything about a person.
demo_costs = Table(
    "demo_costs",
    metadata,
    Column("day", Date, nullable=False),
    Column("feature", Text, nullable=False),
    Column("model", Text, nullable=False),
    Column("calls", Integer, nullable=False, server_default=text("0")),
    Column("input_tokens", BigInteger, nullable=False, server_default=text("0")),
    Column("output_tokens", BigInteger, nullable=False, server_default=text("0")),
    Column("cached_tokens", BigInteger, nullable=False, server_default=text("0")),
    Column("cost_usd", Numeric(14, 6), nullable=False, server_default=text("0")),
    PrimaryKeyConstraint("day", "feature", "model"),
)
demo_starts = Table(
    "demo_starts",
    metadata,
    Column("day", Date, primary_key=True),
    Column("starts", Integer, nullable=False, server_default=text("0")),
)


# The shared exercise catalogue (free-exercise-db): the same for every user, so no user_id
# and no row-level security. Loaded from catalogue.json at startup, not by migrations.
exercises = Table(
    "exercises",
    metadata,
    Column("id", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("category", Text, nullable=False),
    Column("level", Text, nullable=False),
    Column("equipment", Text),
    Column("force", Text),
    Column("mechanic", Text),
    Column("primary_muscles", ARRAY(Text), nullable=False),
    Column("secondary_muscles", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("instructions", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("images", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
)

# The shared food database (USDA FoodData Central, later SG FoodID): the same for every user,
# so no user_id and no row-level security. Loaded from ``infra/foods/*.json`` at startup.
# Nutrients are per 100 g; ``portions`` is a JSON list of {label, grams}.
foods = Table(
    "foods",
    metadata,
    Column("id", Text, primary_key=True),
    Column("source", Text, nullable=False),
    Column("name", Text, nullable=False),
    Column("aliases", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("kcal_100g", Numeric(7, 2), nullable=False),
    Column("protein_g_100g", Numeric(6, 2), nullable=False),
    Column("carbs_g_100g", Numeric(6, 2), nullable=False),
    Column("fat_g_100g", Numeric(6, 2), nullable=False),
    Column("fibre_g_100g", Numeric(6, 2)),
    Column("portions", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    CheckConstraint("source IN ('usda', 'sgfoodid', 'custom')", name="source"),
    CheckConstraint("jsonb_typeof(portions) = 'array'", name="portions_array"),
    CheckConstraint(
        "kcal_100g >= 0 AND protein_g_100g >= 0 AND carbs_g_100g >= 0 AND fat_g_100g >= 0 "
        "AND (fibre_g_100g IS NULL OR fibre_g_100g >= 0)",
        name="not_negative",
    ),
)

# Health -> Gym (migration 0075). A routine's slots are JSONB: they are only ever read and
# written with it. The plan names routines by id inside its JSONB, so deleting a routine
# takes it out of the plan in the same transaction (``application.gym``).
routines = Table(
    "routines",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("name", Text, nullable=False),
    Column("slots", JSONB, nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    UniqueConstraint("id", "user_id"),
    CheckConstraint("jsonb_typeof(slots) = 'array'", name="slots_array"),
    Index("ix_routines_user_id_created_at", "user_id", "created_at"),
)

# One per user: weekly maps a weekday ("0" is Monday) to a routine id, rotation is a list.
training_plans = Table(
    "training_plans",
    metadata,
    _user_fk(),
    Column("kind", Text, nullable=False),
    Column("weekly", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("rotation", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("updated_at", TZ, nullable=False),
    PrimaryKeyConstraint("user_id"),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint("kind IN ('weekly', 'rotation')", name="kind"),
)

# The Gym coach's inputs, one row per user (see migration 0081).
training_profiles = Table(
    "training_profiles",
    metadata,
    _user_fk(),
    Column("days_per_week", Integer),
    Column("session_minutes", Integer),
    Column("equipment", JSONB),
    Column("experience", Text),
    Column("focus", Text),
    Column("updated_at", TZ, nullable=False),
    Column("place", Text),
    PrimaryKeyConstraint("user_id"),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint("place IS NULL OR place IN ('gym', 'home')", name="place"),
    CheckConstraint("days_per_week BETWEEN 1 AND 7", name="days_per_week"),
    CheckConstraint("session_minutes BETWEEN 10 AND 240", name="session_minutes"),
    CheckConstraint("experience IN ('beginner', 'intermediate', 'advanced')", name="experience"),
    CheckConstraint("focus IN ('strength', 'hypertrophy', 'general')", name="focus"),
)

workouts = Table(
    "workouts",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("routine_id", UUID(as_uuid=True)),
    Column("started_at", TZ, nullable=False),
    Column("finished_at", TZ),
    Column("note", Text),
    Column("planned_slots", JSONB),  # the suggestion it started from (migration 0083)
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(
        ["routine_id", "user_id"],
        ["routines.id", "routines.user_id"],
        ondelete="SET NULL (routine_id)",
    ),
    UniqueConstraint("id", "user_id"),
    CheckConstraint("finished_at IS NULL OR finished_at >= started_at", name="finish_after_start"),
    Index("ix_workouts_user_id_started_at", "user_id", "started_at"),
)

# A workout the agent suggested, kept for its Start button; reads ignore one over a day old
# (migration 0083).
workout_suggestions = Table(
    "workout_suggestions",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("focus", Text, nullable=False),
    Column("slots", JSONB, nullable=False),
    Column("minutes", Integer, nullable=False),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    Index("ix_workout_suggestions_user_id_created_at", "user_id", "created_at"),
)

# What a profile was before Prime changed it, for the reply's Undo button; rows older than 30
# minutes are ignored (migration 0084). ``previous`` NULL: there was no profile.
profile_undo = Table(
    "profile_undo",
    metadata,
    Column("token", Text, primary_key=True),
    _user_fk(),
    Column("previous", JSONB),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    Index("ix_profile_undo_user_id_created_at", "user_id", "created_at"),
)

# A weight is stored with its unit, to two places; ``rpe`` is 1 to 10 in steps of 0.5.
workout_sets = Table(
    "workout_sets",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("workout_id", UUID(as_uuid=True), nullable=False),
    Column("exercise_id", Text, nullable=False),
    Column("position", Integer, nullable=False),
    Column("kind", Text, nullable=False),
    Column("reps", Integer),
    Column("weight", Numeric(7, 2)),
    Column("unit", Text, nullable=False),
    Column("seconds", Integer),
    Column("rpe", Numeric(3, 1)),
    Column("done_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(
        ["workout_id", "user_id"],
        ["workouts.id", "workouts.user_id"],
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(["exercise_id"], ["exercises.id"]),
    CheckConstraint("kind IN ('warmup', 'working')", name="kind"),
    CheckConstraint("unit IN ('kg', 'lb')", name="unit"),
    CheckConstraint("reps IS NOT NULL OR seconds IS NOT NULL", name="reps_or_seconds"),
    CheckConstraint("reps IS NULL OR reps > 0", name="reps_positive"),
    CheckConstraint("seconds IS NULL OR seconds > 0", name="seconds_positive"),
    CheckConstraint("weight IS NULL OR weight >= 0", name="weight_not_negative"),
    CheckConstraint(
        "rpe IS NULL OR (rpe BETWEEN 1 AND 10 AND rpe * 2 = round(rpe * 2))", name="rpe"
    ),
    Index("ix_workout_sets_user_id_exercise_id_done_at", "user_id", "exercise_id", "done_at"),
    Index("ix_workout_sets_workout_id_position", "workout_id", "position"),
)


# Health foundation (migration 0076). A sample's value is stored as entered, with its unit.
# Imported samples are unique per (user, source, source name, external id); typed and chat
# entries have no external id, so they are unique per (user, kind, start) instead: a second
# entry for the same moment replaces the first.
health_samples = Table(
    "health_samples",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("kind", Text, nullable=False),
    Column("value", Numeric(12, 3), nullable=False),
    Column("unit", Text, nullable=False),
    Column("start_at", TZ, nullable=False),
    Column("end_at", TZ, nullable=False),
    Column("source", Text, nullable=False),
    Column("source_name", Text),
    Column("external_id", Text),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint(
        "kind IN ('weight', 'body_fat', 'steps', 'active_energy', 'resting_heart_rate', "
        "'hrv', 'sleep', 'workout')",
        name="kind",
    ),
    CheckConstraint(
        "unit IN ('kg', 'lb', 'percent', 'count', 'kcal', 'bpm', 'ms', 'min')", name="unit"
    ),
    CheckConstraint(
        "source IN ('manual', 'chat', 'health_connect', 'healthkit', 'oauth')", name="source"
    ),
    CheckConstraint("value >= 0", name="value_not_negative"),
    CheckConstraint("end_at >= start_at", name="end_after_start"),
    CheckConstraint("(source = 'oauth') = (source_name IS NOT NULL)", name="source_name"),
    Index("ix_health_samples_user_id_kind_start_at", "user_id", "kind", "start_at"),
    Index(
        "uq_health_samples_user_id_source_external_id",
        "user_id",
        "source",
        text("coalesce(source_name, '')"),
        "external_id",
        unique=True,
        postgresql_where=text("external_id IS NOT NULL"),
    ),
    Index(
        "uq_health_samples_manual_user_id_kind_start_at",
        "user_id",
        "kind",
        "start_at",
        unique=True,
        postgresql_where=text("source IN ('manual', 'chat') AND external_id IS NULL"),
    ),
)

# One per user. ``sex_for_equations`` is used only for energy equations.
health_profiles = Table(
    "health_profiles",
    metadata,
    _user_fk(),
    Column("sex_for_equations", Text, nullable=False),
    Column("birth_year", Integer),
    Column("height_cm", Numeric(4, 1)),
    Column("activity_level", Text),
    Column("goal", Text, nullable=False),
    Column("target_rate_pct_per_week", Numeric(4, 2)),
    Column("numbers_free", Boolean, nullable=False, server_default=text("false")),
    Column("ed_history", Boolean, nullable=False, server_default=text("false")),
    Column("unit_system", Text, nullable=False),
    Column("updated_at", TZ, nullable=False),
    PrimaryKeyConstraint("user_id"),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint("sex_for_equations IN ('female', 'male', 'unspecified')", name="sex"),
    CheckConstraint(
        "activity_level IS NULL OR activity_level IN "
        "('sedentary', 'light', 'moderate', 'active', 'very_active')",
        name="activity_level",
    ),
    CheckConstraint("goal IN ('lose', 'maintain', 'gain', 'performance')", name="goal"),
    CheckConstraint("unit_system IN ('metric', 'imperial')", name="unit_system"),
)

# Separate, withdrawable consents beside ``users.health_consent_at`` (the master one). A row
# is kept when withdrawn, so the user can see when they agreed and when they took it back.
health_consents = Table(
    "health_consents",
    metadata,
    _user_fk(),
    Column("scope", Text, nullable=False),
    Column("granted_at", TZ, nullable=False),
    Column("withdrawn_at", TZ),
    PrimaryKeyConstraint("user_id", "scope"),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint(
        "scope IN ('ai_processing', 'source:health_connect', 'source:healthkit', "
        "'source:oauth', 'model_improvement')",
        name="scope",
    ),
    CheckConstraint("withdrawn_at IS NULL OR withdrawn_at >= granted_at", name="withdrawn_after"),
)

# Health safety (migration 0077). When a safety signal first fired: the kind and the time, never
# any text, so the app can offer a soft check-in once.
health_safety_events = Table(
    "health_safety_events",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("kind", Text, nullable=False),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    CheckConstraint(
        "kind IN ('intake_below_floor', 'rapid_loss', 'many_weigh_ins', 'compensating_language')",
        name="kind",
    ),
    Index("ix_health_safety_events_user_id_kind_created_at", "user_id", "kind", "created_at"),
)


def not_demo(user_id: ColumnElement[Any]) -> ColumnElement[bool]:
    """For the sweeps that message people or reach outside services on a schedule: true when
    the row's user is not a public-demo account, which they skip."""
    return (
        ~select(users.c.id)
        .where(users.c.id == user_id, users.c.demo_expires_at.is_not(None))
        .exists()
    )


# Tables LangGraph's Postgres checkpointer creates for itself (migration 0003).
CHECKPOINT_TABLES = frozenset(
    {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}
)


# Food logging (migration 0078). An entry is one eating occasion; its items each keep a
# snapshot of the nutrients computed when they were logged, so a later update of the shared
# ``foods`` table never rewrites what the user ate.
meal_entries = Table(
    "meal_entries",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("meal", Text, nullable=False),
    Column("eaten_at", TZ, nullable=False),
    Column("source", Text, nullable=False),
    Column("note", Text),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    UniqueConstraint("id", "user_id"),
    CheckConstraint("meal IN ('breakfast', 'lunch', 'dinner', 'snack')", name="meal"),
    CheckConstraint("source IN ('chat', 'voice', 'manual', 'photo')", name="source"),
    Index("ix_meal_entries_user_id_eaten_at", "user_id", "eaten_at"),
)

meal_items = Table(
    "meal_items",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("entry_id", UUID(as_uuid=True), nullable=False),
    Column("position", Integer, nullable=False),
    Column("food_id", Text),  # null for an AI estimate or the user's own dish (source_detail)
    Column("source_detail", Text, nullable=False, server_default=text("'db'")),
    Column("grams", Numeric(8, 2), nullable=False),
    Column("portion_label", Text, nullable=False),
    Column("display_name", Text),
    Column("estimate_kind", Text, nullable=False),
    Column("cooking", Text),
    Column("extra_uncertainty", Numeric(4, 2), nullable=False, server_default=text("0")),
    Column("note", Text),
    Column("kcal", Numeric(9, 3), nullable=False),
    Column("protein_g", Numeric(9, 3), nullable=False),
    Column("carbs_g", Numeric(9, 3), nullable=False),
    Column("fat_g", Numeric(9, 3), nullable=False),
    Column("fibre_g", Numeric(9, 3)),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    ForeignKeyConstraint(
        ["entry_id", "user_id"],
        ["meal_entries.id", "meal_entries.user_id"],
        ondelete="CASCADE",
    ),
    ForeignKeyConstraint(["food_id"], ["foods.id"]),
    CheckConstraint(
        "estimate_kind IN ('weighed', 'portion', 'estimated', 'ai_estimate')",
        name="estimate_kind",
    ),
    CheckConstraint("source_detail IN ('db', 'ai_estimate', 'user')", name="source_detail"),
    CheckConstraint(
        "food_id IS NOT NULL OR source_detail IN ('ai_estimate', 'user')", name="food_or_estimate"
    ),
    CheckConstraint(
        "cooking IS NULL OR cooking IN ('fried', 'stir-fried', 'curry/gravy')", name="cooking"
    ),
    CheckConstraint("grams > 0", name="grams_positive"),
    CheckConstraint("extra_uncertainty >= 0", name="extra_uncertainty_not_negative"),
    CheckConstraint(
        "kcal >= 0 AND protein_g >= 0 AND carbs_g >= 0 AND fat_g >= 0 "
        "AND (fibre_g IS NULL OR fibre_g >= 0)",
        name="not_negative",
    ),
    Index("ix_meal_items_entry_id_position", "entry_id", "position"),
)


# A dish the user corrected (migration 0086): what it is made of per 100 g and how much they
# usually have. One per normalised name per user. The portion differs every time they eat, so
# the next meal of it is this composition scaled by that meal's weight.
user_foods = Table(
    "user_foods",
    metadata,
    _uuid_pk(),
    _user_fk(),
    Column("name", Text, nullable=False),
    Column("aliases", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("kcal_100g", Numeric(9, 3), nullable=False),
    Column("protein_g_100g", Numeric(9, 3), nullable=False),
    Column("carbs_g_100g", Numeric(9, 3), nullable=False),
    Column("fat_g_100g", Numeric(9, 3), nullable=False),
    Column("usual_grams", Numeric(8, 2), nullable=False),
    Column("created_at", TZ, nullable=False),
    Column("updated_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    UniqueConstraint("user_id", "name"),
    CheckConstraint(
        "kcal_100g > 0 AND protein_g_100g >= 0 AND carbs_g_100g >= 0 AND fat_g_100g >= 0",
        name="not_negative",
    ),
    CheckConstraint("usual_grams > 0", name="usual_grams_positive"),
)

# A meal item and the user's dish as they were before ``correct_food`` changed them, for the
# reply's Undo button; rows older than 30 minutes are ignored (migration 0086). ``snapshot``
# is JSON the application writes and reads (see ``application.user_foods``).
food_fix_undo = Table(
    "food_fix_undo",
    metadata,
    Column("token", Text, primary_key=True),
    _user_fk(),
    Column("snapshot", JSONB, nullable=False),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"]),
    Index("ix_food_fix_undo_user_id_created_at", "user_id", "created_at"),
)
