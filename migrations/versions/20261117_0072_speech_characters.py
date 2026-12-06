"""Characters of spoken replies each user had each day, for the per-user daily cap.

Spoken replies (``POST /api/speech``) are billed per character, so each user may have
``TTS_DAILY_CHARACTERS`` a day (``TTS_DEMO_DAILY_CHARACTERS`` for a public demo), counted on
the user's own date. One row per user and day with how many characters were spoken: only a
count, never the text or the audio. The same shape as ``serp_searches`` (0070), with
row-level security as on the user's other tables (see 0056): once a transaction names a user
(``app.user_id``) it shows and accepts only that user's rows. Rows go with the user.

Revision ID: 0072
Revises: 0071
Create Date: 2026-11-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0072"
down_revision: str | None = "0071"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied from 0056 on purpose: a migration keeps meaning what it meant.
NAMED = "NULLIF(current_setting('app.user_id', true), '')"
USER = f"{NAMED}::uuid"
NO_USER = f"{NAMED} IS NULL"
POLICY = "nexus_user_rows"


def upgrade() -> None:
    op.create_table(
        "speech_characters",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("characters", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint("characters >= 0", name=op.f("ck_speech_characters_not_negative")),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_speech_characters_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "day", name=op.f("pk_speech_characters")),
    )
    # The app's role is granted new tables by 0056's default privileges.
    op.execute("ALTER TABLE speech_characters ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON speech_characters FOR ALL "
        f"USING ({NO_USER} OR user_id = {USER}) WITH CHECK ({NO_USER} OR user_id = {USER})"
    )


def downgrade() -> None:
    op.execute(f"DROP POLICY {POLICY} ON speech_characters")
    op.drop_table("speech_characters")
