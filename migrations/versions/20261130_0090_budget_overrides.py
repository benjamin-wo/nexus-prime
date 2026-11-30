"""A budget's limit for a single month: the ``budget_overrides`` table.

NOTE FOR WHOEVER MERGES SECOND: if the Health stack merges first, change down_revision to its
head (this revision is deliberately numbered clear of the Health migrations, 0074 to 0086).

Expand-only (see deploy/README.md): one new table, nothing existing is touched or backfilled.
The code that runs before this never reads or writes it, so a rollback of the app is safe.

- ``budget_overrides``: one row per (budget, month) the user gave its own limit, ``period``
  being the first of that month (a CHECK). ``amount`` is more than zero, like a budget's.
  Unique per (budget, period). Tied to the budget by ``(budget_id, user_id)`` and deleted with
  it (``ON DELETE CASCADE``), like ``budget_alerts``. Months without a row use the budget's
  usual limit.
- Row-level security: 0073's pattern for a table tied by ``user_id``.

Revision ID: 0090
Revises: 0073
Create Date: 2026-11-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0090"
down_revision: str | None = "0073"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

POLICY = "nexus_user_rows"
NAMED = "NULLIF(current_setting('app.user_id', true), '')"
USER = f"{NAMED}::uuid"
NO_USER = f"{NAMED} IS NULL"


def upgrade() -> None:
    op.create_table(
        "budget_overrides",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("budget_id", sa.UUID(), nullable=False),
        sa.Column("period", sa.Date(), nullable=False),
        sa.Column("amount", sa.Numeric(19, 4), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_budget_overrides_user_id_users")
        ),
        sa.ForeignKeyConstraint(
            ["budget_id", "user_id"],
            ["budgets.id", "budgets.user_id"],
            name=op.f("fk_budget_overrides_budget_id_user_id_budgets"),
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "budget_id", "period", name=op.f("uq_budget_overrides_budget_id_period")
        ),
        sa.CheckConstraint("amount > 0", name=op.f("ck_budget_overrides_amount_positive")),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f("ck_budget_overrides_currency")),
        sa.CheckConstraint(
            "period = date_trunc('month', period)::date",
            name=op.f("ck_budget_overrides_first_of_month"),
        ),
    )  # fmt: skip
    op.create_index("ix_budget_overrides_user_id_period", "budget_overrides", ["user_id", "period"])

    op.execute("ALTER TABLE budget_overrides ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON budget_overrides FOR ALL "
        f"USING ({NO_USER} OR user_id = {USER}) WITH CHECK ({NO_USER} OR user_id = {USER})"
    )


def downgrade() -> None:
    op.drop_table("budget_overrides")  # takes its policy and index with it
