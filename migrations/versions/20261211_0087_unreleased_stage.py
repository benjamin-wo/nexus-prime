"""Screens and events for the unreleased Stage demo.

Expand step of expand-then-contract (see deploy/README.md): two new tables, nothing else. The
code running before never reads them, and they stay empty unless STAGE_DEMO_ENABLED is set.

``stage_screens``: the screens the voice-first Stage page shows (a template and its payload),
at most one active per user (a partial unique index), with the pinned ones kept at the top of
the recent list. ``stage_events``: what the user did with a screen (opened, glanced,
dismissed) and for how long. Rows are the user's own, deleted with them and by delete-my-data.

Row-level security is the policy 0056 gave the other user-owned tables (copied here on purpose:
a migration keeps meaning what it meant).

Numbered 0087 because PR #326 (``claude/food-ai-first``) takes 0086. Until that lands this
revises 0085; when rebasing onto a main that has 0086, set ``down_revision`` to "0086" so the
chain keeps one head.

Revision ID: 0087
Revises: 0085
Create Date: 2026-12-11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0087"
down_revision: str | None = "0085"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied from 0056.
NAMED = "NULLIF(current_setting('app.user_id', true), '')"
USER = f"{NAMED}::uuid"
NO_USER = f"{NAMED} IS NULL"
POLICY = "nexus_user_rows"

TABLES = ("stage_screens", "stage_events")


def upgrade() -> None:
    op.create_table(
        "stage_screens",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("template", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("glasses_chip", sa.Text(), nullable=False),
        sa.Column("crumb", sa.Text(), nullable=False),
        sa.Column(
            "anchors", postgresql.JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("pinned", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_stage_screens_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", "user_id", name=op.f("pk_stage_screens")),
    )
    op.create_index(
        "uq_stage_screens_user_id_active",
        "stage_screens",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )
    op.create_index(
        "ix_stage_screens_recent",
        "stage_screens",
        ["user_id", sa.text("pinned DESC"), sa.text("updated_at DESC")],
    )
    op.create_table(
        "stage_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("screen_id", sa.Text(), nullable=False),
        sa.Column("event", sa.Text(), nullable=False),
        sa.Column("dwell_ms", sa.Integer(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_stage_events_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["screen_id", "user_id"],
            ["stage_screens.id", "stage_screens.user_id"],
            name=op.f("fk_stage_events_screen_id_stage_screens"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stage_events")),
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
    op.drop_table("stage_events")
    op.drop_index("ix_stage_screens_recent", table_name="stage_screens")
    op.drop_index("uq_stage_screens_user_id_active", table_name="stage_screens")
    op.drop_table("stage_screens")
