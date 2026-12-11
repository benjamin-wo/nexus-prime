"""``user_features`` (migration 0088), on the shared ``metadata``.

Kept out of ``tables.py``, which is at its size limit (tests/unit/test_module_size.py). Anything
that needs the complete schema must import this module as well: the repository, the user-data
registry (``user_data.py``) and Alembic's ``env.py`` do.

One row per user and feature name: whether that user has the feature on, who set it and when.
"""

from sqlalchemy import Boolean, Column, ForeignKeyConstraint, Table, Text, func
from sqlalchemy.dialects.postgresql import UUID

from nexus.infra.db.tables import TZ, metadata

user_features = Table(
    "user_features",
    metadata,
    Column("user_id", UUID(as_uuid=True), primary_key=True),
    Column("feature", Text, primary_key=True),
    Column("enabled", Boolean, nullable=False),
    Column("set_by", Text, nullable=False),
    Column("set_at", TZ, nullable=False, server_default=func.now()),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
)
