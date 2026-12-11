"""Tables of the unreleased Stage demo (migration 0086), on the shared ``metadata``.

Kept out of ``tables.py``, which is at its size limit (tests/unit/test_module_size.py). Anything
that needs the complete schema must import this module as well: the repository, the user-data
registry (``user_data.py``) and Alembic's ``env.py`` do.

``stage_screens``: the screens the voice-first page shows (a template and its payload), at most
one active per user (a partial unique index). ``stage_events``: what the user did with one.
Demo data, not part of the product.
"""

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    Table,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID

from nexus.infra.db.tables import TZ, metadata

stage_screens = Table(
    "stage_screens",
    metadata,
    Column("id", Text, primary_key=True),
    Column("user_id", UUID(as_uuid=True), primary_key=True),
    Column("template", Text, nullable=False),
    Column("title", Text, nullable=False),
    Column("glasses_chip", Text, nullable=False),
    Column("crumb", Text, nullable=False),
    Column("anchors", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("payload", JSONB, nullable=False),
    Column("is_active", Boolean, nullable=False, server_default=text("false")),
    Column("pinned", Boolean, nullable=False, server_default=text("false")),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    Column("updated_at", TZ, nullable=False, server_default=func.now()),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    Index(
        "uq_stage_screens_user_id_active",
        "user_id",
        unique=True,
        postgresql_where=text("is_active"),
    ),
    Index("ix_stage_screens_recent", "user_id", text("pinned DESC"), text("updated_at DESC")),
)

stage_events = Table(
    "stage_events",
    metadata,
    Column("id", BigInteger, Identity(), primary_key=True),
    Column("user_id", UUID(as_uuid=True), nullable=False),
    Column("screen_id", Text, nullable=False),
    Column("event", Text, nullable=False),
    Column("dwell_ms", Integer),
    Column("created_at", TZ, nullable=False, server_default=func.now()),
    ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    ForeignKeyConstraint(
        ["screen_id", "user_id"],
        ["stage_screens.id", "stage_screens.user_id"],
        ondelete="CASCADE",
    ),
)
