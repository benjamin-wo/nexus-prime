"""Optional private watch for a trip day."""

import sqlalchemy as sa
from alembic import op

revision = "0093"
down_revision = "0092"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("trips", sa.Column("watch_day", sa.Date()))
    op.add_column("trips", sa.Column("watch_city", sa.Text()))
    op.add_column("trips", sa.Column("family_start", sa.Time()))
    op.add_column("trips", sa.Column("family_end", sa.Time()))
    op.create_check_constraint(
        "day_watch",
        "trips",
        "(family_start IS NULL AND family_end IS NULL OR "
        "family_start IS NOT NULL AND family_end IS NOT NULL AND family_start < family_end) "
        "AND (watch_day IS NOT NULL OR (watch_city IS NULL AND family_start IS NULL))",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_trips_day_watch"), "trips", type_="check")
    for field in ("family_end", "family_start", "watch_city", "watch_day"):
        op.drop_column("trips", field)
