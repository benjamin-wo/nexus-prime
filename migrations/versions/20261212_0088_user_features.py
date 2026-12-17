"""Per-user feature switches (ADR 0007, "Introducing it without affecting current users").

Expand step of expand-then-contract (see deploy/README.md): one new table, nothing else. The
code running before never reads it. A user with no row has no feature switched on, so nothing
changes for anyone until a row is written.

``user_features``: one row per user and feature name (``stage`` first), ``enabled`` on or off,
who set it (``seed`` for the owner's startup row, otherwise the owner's or the user's own
action) and when. The row is the user's own: deleted with them and by delete-my-data, and
exported with their data.

Row-level security is the policy 0056 gave the other user-owned tables (copied here on purpose:
a migration keeps meaning what it meant).

Revision ID: 0088
Revises: 0087
Create Date: 2026-12-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0088"
down_revision: str | None = "0087"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied from 0056.
NAMED = "NULLIF(current_setting('app.user_id', true), '')"
USER = f"{NAMED}::uuid"
NO_USER = f"{NAMED} IS NULL"
POLICY = "nexus_user_rows"

TABLE = "user_features"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("feature", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("set_by", sa.Text(), nullable=False),
        sa.Column(
            "set_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_user_features_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "feature", name=op.f("pk_user_features")),
    )
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON {TABLE} FOR ALL "
        f"USING ({NO_USER} OR user_id = {USER}) WITH CHECK ({NO_USER} OR user_id = {USER})"
    )


def downgrade() -> None:
    op.execute(f"DROP POLICY {POLICY} ON {TABLE}")
    op.drop_table(TABLE)
