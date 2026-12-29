"""Space suggestions: what the chat's suggestions remember (ADR 0009, plan Phase 4).

Expand step of expand-then-contract (see deploy/README.md): one new table, nothing else. The code
running before never reads it, and nothing writes it until spaces are switched on for a user and
Prime suggests something.

``space_suggestions``: one row per fact the suggestions must remember, and never a word the user
wrote. ``kind`` is ``shown`` (a suggestion was shown, for the limit of two a day; the code prunes
them after two days), ``never`` (the user tapped "Don't suggest this": a space, or a short
normalised subject key of at most 40 characters, until they reset it in Settings), ``not_now``
(the user tapped "Not now" on an offer: that subject is quiet until ``until``, 14 days) or ``off``
(the user's own switch in Settings, one row). A space's rows go with it (cascade). Row-level
security is the policy 0056 gave the other user-owned tables (copied here on purpose: a migration
keeps meaning what it meant).

Revision ID: 0096
Revises: 0095
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0096"
down_revision: str | None = "0095"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied from 0056.
NAMED = "NULLIF(current_setting('app.user_id', true), '')"
USER = f"{NAMED}::uuid"
NO_USER = f"{NAMED} IS NULL"
POLICY = "nexus_user_rows"


def upgrade() -> None:
    op.create_table(
        "space_suggestions",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("space_id", sa.UUID(), nullable=True),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_space_suggestions_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["space_id", "user_id"],
            ["spaces.id", "spaces.user_id"],
            name=op.f("fk_space_suggestions_space_id_user_id_spaces"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_space_suggestions")),
        sa.CheckConstraint(
            "kind IN ('shown', 'never', 'not_now', 'off')",
            name=op.f("ck_space_suggestions_kind"),
        ),
        sa.CheckConstraint(
            "space_id IS NULL OR subject IS NULL", name=op.f("ck_space_suggestions_one_subject")
        ),
        sa.CheckConstraint(
            "subject IS NULL OR char_length(subject) BETWEEN 1 AND 40",
            name=op.f("ck_space_suggestions_subject"),
        ),
        sa.CheckConstraint(
            "kind <> 'not_now' OR until IS NOT NULL",
            name=op.f("ck_space_suggestions_not_now_until"),
        ),
    )
    op.create_index(
        "ix_space_suggestions_user_id_kind_created_at",
        "space_suggestions",
        ["user_id", "kind", "created_at"],
    )
    op.create_index(
        "uq_space_suggestions_never_space",
        "space_suggestions",
        ["user_id", "kind", "space_id"],
        unique=True,
        postgresql_where=sa.text("space_id IS NOT NULL"),
    )
    op.create_index(
        "uq_space_suggestions_subject",
        "space_suggestions",
        ["user_id", "kind", "subject"],
        unique=True,
        postgresql_where=sa.text("subject IS NOT NULL"),
    )
    op.create_index(
        "uq_space_suggestions_off",
        "space_suggestions",
        ["user_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'off'"),
    )
    op.execute("ALTER TABLE space_suggestions ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON space_suggestions FOR ALL "
        f"USING ({NO_USER} OR user_id = {USER}) WITH CHECK ({NO_USER} OR user_id = {USER})"
    )


def downgrade() -> None:
    op.execute(f"DROP POLICY {POLICY} ON space_suggestions")
    op.drop_table("space_suggestions")
