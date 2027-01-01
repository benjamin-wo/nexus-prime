"""Lookups for an Undo button (``application.undo_ports``): which of a reply's changes can still
be taken back, and whether anything touched the same thing since. Every query filters on
user_id."""

from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.domain.ledger import Revision, RevisionKind, UserId
from nexus.domain.trip_changes import TripChange
from nexus.infra.db.tables import transaction_revisions, trip_changes


def revision_of(row: Any) -> Revision:
    return Revision(
        id=row.id,
        user_id=UserId(row.user_id),
        transaction_id=row.transaction_id,
        kind=RevisionKind(row.kind),
        before=row.before,
        created_at=row.created_at,
        undone_at=row.undone_at,
    )


class SqlUndoLog:
    def __init__(self, connection: AsyncConnection) -> None:
        self._db = connection

    async def open_revisions(self, user_id: UserId, ids: Sequence[int]) -> list[Revision]:
        r = transaction_revisions.c
        rows = await self._db.execute(
            select(transaction_revisions)
            .where(r.user_id == user_id, r.id.in_(list(ids)), r.undone_at.is_(None))
            .order_by(r.id.desc())
            .with_for_update()
        )
        return [revision_of(row) for row in rows]

    async def edited_since(
        self, user_id: UserId, revision: Revision, ignoring: Sequence[int]
    ) -> bool:
        r = transaction_revisions.c
        found = await self._db.execute(
            select(r.id)
            .where(
                r.user_id == user_id,
                r.transaction_id == revision.transaction_id,
                r.id > revision.id,
                r.id.not_in(list(ignoring)),
                r.undone_at.is_(None),
            )
            .limit(1)
        )
        return found.first() is not None

    async def trip_changed_since(self, user_id: UserId, change: TripChange) -> bool:
        c = trip_changes.c
        mine = select(c.seq).where(c.id == change.id, c.user_id == user_id).scalar_subquery()
        found = await self._db.execute(
            select(c.id)
            .where(
                c.user_id == user_id,
                c.booking_id == change.booking_id,
                c.undone_at.is_(None),
                c.seq > mine,
                c.batch.is_distinct_from(change.batch),
            )
            .limit(1)
        )
        return found.first() is not None
