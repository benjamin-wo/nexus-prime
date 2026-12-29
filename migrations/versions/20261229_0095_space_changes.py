"""Space changes: the request id and the Undo of each change to a space (ADR 0009).

Expand step of expand-then-contract (see deploy/README.md): one new table, nothing else. The
code running before never reads it, and nothing writes it until spaces are switched on for a
user.

``space_changes``: one row per change a user made to a space. ``op_id`` is the client's request
id, unique per user, so the same request sent twice (or at the same moment) changes things once.
``id`` is the Undo token (single use: ``used_at``; kept 24 hours by the code). ``undo`` is the
recipe that restores exactly that change, with copies of what changed, so it is deleted with the
space (cascade) and with the user. Row-level security is the policy 0056 gave the other
user-owned tables (copied here on purpose: a migration keeps meaning what it meant).

Revision ID: 0095
Revises: 0094
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0095"
down_revision: str | None = "0094"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied from 0056.
NAMED = "NULLIF(current_setting('app.user_id', true), '')"
USER = f"{NAMED}::uuid"
NO_USER = f"{NAMED} IS NULL"
POLICY = "nexus_user_rows"


def upgrade() -> None:
    op.create_table(
        "space_changes",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("space_id", sa.UUID(), nullable=False),
        sa.Column("op_id", sa.UUID(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("changed", postgresql.JSONB(), nullable=False),
        sa.Column("undo", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_space_changes_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["space_id", "user_id"],
            ["spaces.id", "spaces.user_id"],
            name=op.f("fk_space_changes_space_id_user_id_spaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_space_changes")),
        sa.UniqueConstraint("user_id", "op_id", name=op.f("uq_space_changes_user_id_op_id")),
    )
    op.create_index(
        "ix_space_changes_user_id_created_at", "space_changes", ["user_id", "created_at"]
    )
    op.execute("ALTER TABLE space_changes ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON space_changes FOR ALL "
        f"USING ({NO_USER} OR user_id = {USER}) WITH CHECK ({NO_USER} OR user_id = {USER})"
    )


def downgrade() -> None:
    op.execute(f"DROP POLICY {POLICY} ON space_changes")
    op.drop_table("space_changes")
