"""Health safety events, where 0077 was skipped.

0078 and 0079 reached production before 0077, which was then slotted in beneath them. Alembic
only looks at the revision a database is on, so a database already past 0078 counted 0077 as
done and never got ``health_safety_events``. Everything that reads it failed there: delete my
data, the clean-up of expired demos, the data export and the health safety check-ins.

This makes the table where it is missing, exactly as 0077 does, and does nothing where it is
there. (A new migration goes after the newest one on main, never beneath it.)

Revision ID: 0089
Revises: 0088
Create Date: 2026-12-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0089"
down_revision: str | None = "0088"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied from 0077.
NAMED = "NULLIF(current_setting('app.user_id', true), '')"
USER = f"{NAMED}::uuid"
NO_USER = f"{NAMED} IS NULL"
POLICY = "nexus_user_rows"
TABLE = "health_safety_events"


def upgrade() -> None:
    if sa.inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kind IN ('intake_below_floor', 'rapid_loss', 'many_weigh_ins', "
            "'compensating_language')",
            name=op.f("ck_health_safety_events_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_health_safety_events_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_health_safety_events")),
    )
    op.create_index(
        "ix_health_safety_events_user_id_kind_created_at", TABLE, ["user_id", "kind", "created_at"]
    )
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON {TABLE} FOR ALL "
        f"USING ({NO_USER} OR user_id = {USER}) WITH CHECK ({NO_USER} OR user_id = {USER})"
    )


def downgrade() -> None:
    """Nothing: the table is 0077's, whose downgrade drops it."""
