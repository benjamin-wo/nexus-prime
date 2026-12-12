"""Dishes the user corrected, remembered for next time; and Undo for a correction.

Expand step of expand-then-contract (see deploy/README.md): two new tables, and two check
constraints on ``meal_items`` widened (so the code running before, which never writes the new
value, keeps working).

``user_foods``: a dish the user corrected (in the Edit sheet or by chat), kept as what it is
made of per 100 g plus the weight they usually have, because the portion differs every time they
eat it. One row per normalised name per user. ``meal_items.source_detail`` may now be ``user``
(an item scaled from such a dish); like an AI estimate it has no ``food_id``.

``food_fix_undo``: when Prime applies a correction from chat, the item and the dish as they were
go here under a random token, and the reply's Undo button carries that token. Pressing it puts
them back if the row is under 30 minutes old. Same pattern as ``profile_undo`` (0084).

Both tables are the user's own: the data export, delete-my-data and row-level security cover
them. The policy is the one 0056 gave the other user-owned tables (copied here on purpose: a
migration keeps meaning what it meant).

Revision ID: 0086
Revises: 0088 (the Stage migrations 0087 and 0088 reached production first)
Create Date: 2026-11-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0086"
down_revision: str | None = "0088"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copied from 0056.
NAMED = "NULLIF(current_setting('app.user_id', true), '')"
USER = f"{NAMED}::uuid"
NO_USER = f"{NAMED} IS NULL"
POLICY = "nexus_user_rows"


def _row_security(table: str) -> None:
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY {POLICY} ON {table} FOR ALL "
        f"USING ({NO_USER} OR user_id = {USER}) WITH CHECK ({NO_USER} OR user_id = {USER})"
    )


def upgrade() -> None:
    op.create_table(
        "user_foods",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "aliases",
            postgresql.ARRAY(sa.Text()),
            server_default=sa.text("'{}'::text[]"),
            nullable=False,
        ),
        sa.Column("kcal_100g", sa.Numeric(9, 3), nullable=False),
        sa.Column("protein_g_100g", sa.Numeric(9, 3), nullable=False),
        sa.Column("carbs_g_100g", sa.Numeric(9, 3), nullable=False),
        sa.Column("fat_g_100g", sa.Numeric(9, 3), nullable=False),
        sa.Column("usual_grams", sa.Numeric(8, 2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "kcal_100g > 0 AND protein_g_100g >= 0 AND carbs_g_100g >= 0 AND fat_g_100g >= 0",
            name=op.f("ck_user_foods_not_negative"),
        ),
        sa.CheckConstraint("usual_grams > 0", name=op.f("ck_user_foods_usual_grams_positive")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_foods_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_foods")),
        sa.UniqueConstraint("user_id", "name", name=op.f("uq_user_foods_user_id_name")),
    )
    _row_security("user_foods")

    op.create_table(
        "food_fix_undo",
        sa.Column("token", sa.Text(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_food_fix_undo_user_id_users")
        ),
        sa.PrimaryKeyConstraint("token", name=op.f("pk_food_fix_undo")),
    )
    op.create_index(
        "ix_food_fix_undo_user_id_created_at", "food_fix_undo", ["user_id", "created_at"]
    )
    _row_security("food_fix_undo")

    op.drop_constraint(op.f("ck_meal_items_food_or_estimate"), "meal_items", type_="check")
    op.drop_constraint(op.f("ck_meal_items_source_detail"), "meal_items", type_="check")
    op.create_check_constraint(
        op.f("ck_meal_items_source_detail"),
        "meal_items",
        "source_detail IN ('db', 'ai_estimate', 'user')",
    )
    op.create_check_constraint(
        op.f("ck_meal_items_food_or_estimate"),
        "meal_items",
        "food_id IS NOT NULL OR source_detail IN ('ai_estimate', 'user')",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_meal_items_food_or_estimate"), "meal_items", type_="check")
    op.drop_constraint(op.f("ck_meal_items_source_detail"), "meal_items", type_="check")
    # An item scaled from a dish has no food row to go back to: it is removed, as 0082 does.
    op.execute("DELETE FROM meal_items WHERE source_detail = 'user'")
    op.create_check_constraint(
        op.f("ck_meal_items_source_detail"),
        "meal_items",
        "source_detail IN ('db', 'ai_estimate')",
    )
    op.create_check_constraint(
        op.f("ck_meal_items_food_or_estimate"),
        "meal_items",
        "food_id IS NOT NULL OR source_detail = 'ai_estimate'",
    )
    op.execute(f"DROP POLICY {POLICY} ON food_fix_undo")
    op.drop_table("food_fix_undo")
    op.execute(f"DROP POLICY {POLICY} ON user_foods")
    op.drop_table("user_foods")
