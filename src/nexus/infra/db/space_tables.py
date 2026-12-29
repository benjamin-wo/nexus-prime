"""``spaces`` and ``space_items`` (migration 0094), on the shared ``metadata``.

Kept out of ``tables.py``, which is at its size limit (tests/unit/test_module_size.py). Anything
that needs the complete schema must import this module as well: the repository, the user-data
registry (``user_data.py``), Alembic's ``env.py`` and the schema test do.

``spaces``: a user's page about something they are working on (ADR 0009): title, look, an
optional goal date and budget, active or archived, the layout (a flat list of blocks, JSON) and
a ``version`` that a change must name, so two devices cannot overwrite each other.
``space_items``: what a space owns (measures, results, tasks, people, costs, notes), in order.
``data`` holds the kind's own fields. Two fields are real columns so the database can hold them
to account: a result's ``measure_id`` (same space; deleting the measure deletes its results) and
a cost's ``transaction_id`` (the same user's ledger transaction, linked once per space; if the
transaction is deleted for good the link is cleared and the cost reads as removed).

``space_suggestions`` (migration 0096) is what the chat's suggestions must remember: a count of
what was shown today, the user's "Don't suggest this" and "Not now", and their switch. No message
text is ever stored there.

A space with ``tracks_body`` holds health data. Its rows are exported and deleted with the rest
of the user's data, and never copied into logs.
"""

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    ForeignKeyConstraint,
    Index,
    Integer,
    Table,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from nexus.infra.db.tables import CURRENCY, MONEY, TZ, metadata

spaces = Table(
    "spaces",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("title", Text, nullable=False),
    Column("look", Text, nullable=False),
    Column("goal_date", Date),
    Column("budget_amount", MONEY),
    Column("budget_currency", CURRENCY),
    Column("status", Text, nullable=False, server_default=text("'active'")),
    Column("tracks_body", Boolean, nullable=False, server_default=text("false")),
    Column("layout", JSONB, nullable=False),
    Column("version", Integer, nullable=False, server_default=text("1")),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    Column("updated_at", TZ, nullable=False, server_default=func.now()),
    Column("archived_at", TZ),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    UniqueConstraint("id", "user_id"),
    CheckConstraint("char_length(title) BETWEEN 1 AND 60", name="title_length"),
    CheckConstraint("status IN ('active', 'archived')", name="status"),
    CheckConstraint("(status = 'archived') = (archived_at IS NOT NULL)", name="archived_at"),
    CheckConstraint("(budget_amount IS NULL) = (budget_currency IS NULL)", name="budget_pair"),
    CheckConstraint("budget_amount IS NULL OR budget_amount > 0", name="budget_positive"),
    CheckConstraint("version >= 1", name="version_positive"),
    Index("ix_spaces_user_id_status_updated_at", "user_id", "status", text("updated_at DESC")),
)

space_items = Table(
    "space_items",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("space_id", UUID(as_uuid=True), nullable=False),
    Column("kind", Text, nullable=False),
    Column("position", Integer, nullable=False),
    Column("data", JSONB, nullable=False),
    # A result's measure: another item of the same space; deleted with it.
    Column("measure_id", UUID(as_uuid=True)),
    # A cost's linked ledger transaction (the user's own), cleared if it is deleted for good.
    Column("transaction_id", UUID(as_uuid=True)),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    Column("updated_at", TZ, nullable=False, server_default=func.now()),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    ForeignKeyConstraint(
        ["space_id", "user_id"], ["spaces.id", "spaces.user_id"], ondelete="CASCADE"
    ),
    ForeignKeyConstraint(
        ["measure_id", "space_id"], ["space_items.id", "space_items.space_id"], ondelete="CASCADE"
    ),
    ForeignKeyConstraint(
        ["transaction_id", "user_id"],
        ["transactions.id", "transactions.user_id"],
        ondelete="SET NULL (transaction_id)",
    ),
    UniqueConstraint("id", "space_id"),
    CheckConstraint("kind IN ('measure', 'result', 'task', 'person', 'cost', 'note')", name="kind"),
    CheckConstraint("position >= 0", name="position_positive"),
    CheckConstraint("(kind = 'result') = (measure_id IS NOT NULL)", name="result_has_measure"),
    CheckConstraint("transaction_id IS NULL OR kind = 'cost'", name="link_is_a_cost"),
    Index("ix_space_items_space_id_position", "space_id", "position"),
    Index(
        "uq_space_items_space_id_transaction_id",
        "space_id",
        "transaction_id",
        unique=True,
        postgresql_where=text("transaction_id IS NOT NULL"),
    ),
    Index(
        "ix_space_items_transaction_id",
        "transaction_id",
        postgresql_where=text("transaction_id IS NOT NULL"),
    ),
)

# What each change to a space left behind (migration 0095): the client's request id, so the same
# request changes things once, and the recipe that puts exactly that change back (``undo``), under
# a token that is single use and expires. The recipe holds copies of what changed, so it goes with
# the space and the user, and is deleted with them.
space_changes = Table(
    "space_changes",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),  # the Undo token
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("space_id", UUID(as_uuid=True), nullable=False),
    Column("op_id", UUID(as_uuid=True), nullable=False),
    Column("label", Text, nullable=False),
    Column("changed", JSONB, nullable=False),  # the ids of the items the change touched
    Column("undo", JSONB),  # None: nothing to put back
    Column("created_at", TZ, nullable=False),
    Column("used_at", TZ),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    ForeignKeyConstraint(
        ["space_id", "user_id"], ["spaces.id", "spaces.user_id"], ondelete="CASCADE"
    ),
    UniqueConstraint("user_id", "op_id"),
    Index("ix_space_changes_user_id_created_at", "user_id", "created_at"),
)

# What the chat's suggestions remember (migration 0096), never a word the user wrote. ``kind``:
# ``shown`` (one row for each suggestion shown, to hold the two-a-day limit; pruned after two
# days), ``never`` ("Don't suggest this": a space, or a short normalised subject key, until the
# user resets it), ``not_now`` (a subject, quiet until ``until``) and ``off`` (the user's own
# switch: one row). A space's rows go with it.
space_suggestions = Table(
    "space_suggestions",
    metadata,
    Column("id", UUID(as_uuid=True), primary_key=True),
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("kind", Text, nullable=False),
    Column("space_id", UUID(as_uuid=True)),
    Column("subject", Text),
    Column("until", TZ),
    Column("created_at", TZ, nullable=False),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    ForeignKeyConstraint(
        ["space_id", "user_id"], ["spaces.id", "spaces.user_id"], ondelete="CASCADE"
    ),
    CheckConstraint("kind IN ('shown', 'never', 'not_now', 'off')", name="kind"),
    CheckConstraint("space_id IS NULL OR subject IS NULL", name="one_subject"),
    CheckConstraint("subject IS NULL OR char_length(subject) BETWEEN 1 AND 40", name="subject"),
    CheckConstraint("kind <> 'not_now' OR until IS NOT NULL", name="not_now_until"),
    Index("ix_space_suggestions_user_id_kind_created_at", "user_id", "kind", "created_at"),
    Index(
        "uq_space_suggestions_never_space",
        "user_id",
        "kind",
        "space_id",
        unique=True,
        postgresql_where=text("space_id IS NOT NULL"),
    ),
    Index(
        "uq_space_suggestions_subject",
        "user_id",
        "kind",
        "subject",
        unique=True,
        postgresql_where=text("subject IS NOT NULL"),
    ),
    Index(
        "uq_space_suggestions_off",
        "user_id",
        unique=True,
        postgresql_where=text("kind = 'off'"),
    ),
)
