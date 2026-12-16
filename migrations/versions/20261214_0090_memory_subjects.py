"""Subjects for memories: who or what each memory is about.

Expand step of expand-then-contract (see deploy/README.md): one nullable JSONB column,
nothing else. The code running before never reads it.

``memories.subjects``: NULL means not sorted yet; ``[]`` means sorted, about nobody in
particular; otherwise a JSON list of up to 3 ``{"name", "kind"}`` objects (kind is
``person``, ``place``, ``trip`` or ``habit``). The column sits on ``memories``, which is
already covered by data export, delete-my-data and row-level security.

Revision ID: 0090
Revises: 0086
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0090"
down_revision: str | None = "0086"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("memories", sa.Column("subjects", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("memories", "subjects")
