"""Schema for the expiring cache of public observations."""

from sqlalchemy import Column, DateTime, Index, MetaData, PrimaryKeyConstraint, Table, Text
from sqlalchemy.dialects.postgresql import JSONB


def make_external_cache(metadata: MetaData) -> Table:
    # Answers from outside services (travel times, weather) kept for as long as the in-memory
    # caches keep them, so a deploy doesn't empty them. Shared by all users: the key is a hash
    # of what was asked (coordinates, dates, a way of travelling), never a user or a name, and
    # the value is only the answer (migration 0060).
    return Table(
        "external_cache",
        metadata,
        Column("key", Text, nullable=False),
        Column("kind", Text, nullable=False),
        Column("value", JSONB, nullable=False),
        Column("expires_at", DateTime(timezone=True), nullable=False),
        PrimaryKeyConstraint("key"),
        Index("ix_external_cache_expires_at", "expires_at"),
    )
