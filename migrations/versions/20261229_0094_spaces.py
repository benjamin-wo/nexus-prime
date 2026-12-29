"""Spaces: a page of the user's own for something they are working on (ADR 0009).

Expand step of expand-then-contract (see deploy/README.md): two new tables, nothing else. The
code running before never reads them, and nothing writes them until spaces are switched on for a
user (``SPACES_ENABLED`` and the per-user feature switch).

``spaces``: title, look, an optional goal date and budget, active or archived, the layout (a
flat list of blocks, JSON) and a ``version`` that every change names, so two devices cannot
overwrite each other.

``space_items``: what a space owns (measures, results, tasks, people, costs, notes), in order,
the kind's own fields in ``data``. Two fields are real columns so the database holds them to
account. A result's ``measure_id`` points at another item of the same space (composite foreign
key) and goes when the measure does. A cost's ``transaction_id`` points at the same user's
ledger transaction (composite foreign key, so another user's is refused), at most once per space
(partial unique index); if the transaction is deleted for good the link is cleared
(``SET NULL (transaction_id)``, Postgres 15 and later, as 0065 does) and the cost reads as
removed. A linked cost's amount is never copied: it is always read from the ledger.

A space may track the body (``tracks_body``): its rows are then health data, exported and
deleted with the rest of the user's data.

Row-level security is the policy 0056 gave the other user-owned tables (copied here on purpose:
a migration keeps meaning what it meant).

Revision ID: 0094
Revises: 0093
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0094"
down_revision: str | None = "0093"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied from 0056.
NAMED = "NULLIF(current_setting('app.user_id', true), '')"
USER = f"{NAMED}::uuid"
NO_USER = f"{NAMED} IS NULL"
POLICY = "nexus_user_rows"

TABLES = ("spaces", "space_items")


def upgrade() -> None:
    op.create_table(
        "spaces",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("look", sa.Text(), nullable=False),
        sa.Column("goal_date", sa.Date(), nullable=True),
        sa.Column("budget_amount", sa.Numeric(19, 4), nullable=True),
        sa.Column("budget_currency", sa.String(length=3), nullable=True),
        sa.Column("status", sa.Text(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("tracks_body", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("layout", postgresql.JSONB(), nullable=False),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "char_length(title) BETWEEN 1 AND 60", name=op.f("ck_spaces_title_length")
        ),
        sa.CheckConstraint("status IN ('active', 'archived')", name=op.f("ck_spaces_status")),
        sa.CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)", name=op.f("ck_spaces_archived_at")
        ),
        sa.CheckConstraint(
            "(budget_amount IS NULL) = (budget_currency IS NULL)",
            name=op.f("ck_spaces_budget_pair"),
        ),
        sa.CheckConstraint(
            "budget_amount IS NULL OR budget_amount > 0", name=op.f("ck_spaces_budget_positive")
        ),
        sa.CheckConstraint("version >= 1", name=op.f("ck_spaces_version_positive")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_spaces_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_spaces")),
        sa.UniqueConstraint("id", "user_id", name=op.f("uq_spaces_id_user_id")),
    )
    op.create_index(
        "ix_spaces_user_id_status_updated_at",
        "spaces",
        ["user_id", "status", sa.text("updated_at DESC")],
    )
    op.create_table(
        "space_items",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("space_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.Column("measure_id", sa.UUID(), nullable=True),
        sa.Column("transaction_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "kind IN ('measure', 'result', 'task', 'person', 'cost', 'note')",
            name=op.f("ck_space_items_kind"),
        ),
        sa.CheckConstraint("position >= 0", name=op.f("ck_space_items_position_positive")),
        sa.CheckConstraint(
            "(kind = 'result') = (measure_id IS NOT NULL)",
            name=op.f("ck_space_items_result_has_measure"),
        ),
        sa.CheckConstraint(
            "transaction_id IS NULL OR kind = 'cost'", name=op.f("ck_space_items_link_is_a_cost")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_space_items_user_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["space_id", "user_id"],
            ["spaces.id", "spaces.user_id"],
            name=op.f("fk_space_items_space_id_user_id_spaces"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["measure_id", "space_id"],
            ["space_items.id", "space_items.space_id"],
            name=op.f("fk_space_items_measure_id_space_id_space_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_id", "user_id"],
            ["transactions.id", "transactions.user_id"],
            name=op.f("fk_space_items_transaction_id_user_id_transactions"),
            ondelete="SET NULL (transaction_id)",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_space_items")),
        sa.UniqueConstraint("id", "space_id", name=op.f("uq_space_items_id_space_id")),
    )
    op.create_index("ix_space_items_space_id_position", "space_items", ["space_id", "position"])
    op.create_index(
        "uq_space_items_space_id_transaction_id",
        "space_items",
        ["space_id", "transaction_id"],
        unique=True,
        postgresql_where=sa.text("transaction_id IS NOT NULL"),
    )
    op.create_index(
        "ix_space_items_transaction_id",
        "space_items",
        ["transaction_id"],
        postgresql_where=sa.text("transaction_id IS NOT NULL"),
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY {POLICY} ON {table} FOR ALL "
            f"USING ({NO_USER} OR user_id = {USER}) WITH CHECK ({NO_USER} OR user_id = {USER})"
        )


def downgrade() -> None:
    for table in reversed(TABLES):
        op.execute(f"DROP POLICY {POLICY} ON {table}")
    op.drop_table("space_items")
    op.drop_table("spaces")
