"""Optional owner-only currency target on a trip. Existing trips have no watch."""

import sqlalchemy as sa
from alembic import op

revision = "0092"
down_revision = "0091"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("trips", sa.Column("watch_amount", sa.Numeric(19, 4)))
    op.add_column("trips", sa.Column("watch_ceiling", sa.Numeric(19, 4)))
    op.create_check_constraint(
        "rate_watch",
        "trips",
        "(watch_amount IS NULL AND watch_ceiling IS NULL) OR "
        "(watch_amount IS NOT NULL AND watch_ceiling IS NOT NULL "
        "AND watch_amount > 0 AND watch_ceiling > 0)",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_trips_rate_watch"), "trips", type_="check")
    op.drop_column("trips", "watch_ceiling")
    op.drop_column("trips", "watch_amount")
