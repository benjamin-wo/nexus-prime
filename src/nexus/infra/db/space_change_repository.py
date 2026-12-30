"""The request ids and Undo recipes of changes to spaces (``space_changes``, migration 0095).

A request id is held with a per-user advisory lock for the length of the transaction, so the same
request sent twice at the same moment is handled one after the other and the second sees the
first's record. The unique index on (user, request id) holds behind that. Row-level security
shows each user only their own rows, so another user's token reads as absent.
"""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application.space_ports import ChangeRecord
from nexus.domain.ledger import UserId
from nexus.domain.spaces import SpaceId
from nexus.infra.db.space_tables import space_changes

OPEN_CHANGES = 50  # the most ``open_since`` reads: more than any one reply makes


def _record(row: Any) -> ChangeRecord:
    return ChangeRecord(
        id=row.id,
        user_id=UserId(row.user_id),
        space_id=SpaceId(row.space_id),
        op_id=row.op_id,
        label=row.label,
        changed=tuple(UUID(i) for i in row.changed),
        created_at=row.created_at,
        undo=row.undo,
        used_at=row.used_at,
    )


class SqlSpaceChangeRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self._c = connection

    async def hold_op(self, user_id: UserId, op_id: UUID) -> None:
        await self._c.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"space-op:{user_id}:{op_id}"},
        )

    async def by_op(self, user_id: UserId, op_id: UUID) -> ChangeRecord | None:
        c = space_changes.c
        row = (
            await self._c.execute(
                select(space_changes).where(c.user_id == user_id, c.op_id == op_id)
            )
        ).first()
        return _record(row) if row else None

    async def add(self, record: ChangeRecord) -> None:
        c = space_changes.c
        newest = select(func.max(c.created_at)).where(c.user_id == record.user_id).scalar_subquery()
        at = func.greatest(
            record.created_at, func.coalesce(newest + timedelta(microseconds=1), record.created_at)
        )
        await self._c.execute(
            insert(space_changes).values(
                id=record.id,
                user_id=record.user_id,
                space_id=record.space_id,
                op_id=record.op_id,
                label=record.label,
                changed=[str(i) for i in record.changed],
                undo=record.undo,
                created_at=at,
                used_at=record.used_at,
            )
        )

    async def open_since(self, user_id: UserId, since: datetime) -> list[ChangeRecord]:
        c = space_changes.c
        found = await self._c.execute(
            select(space_changes)
            .where(
                c.user_id == user_id,
                c.used_at.is_(None),
                c.created_at >= since,
            )
            .order_by(c.created_at.desc())
            .limit(OPEN_CHANGES)
        )
        return [_record(row) for row in found if row.undo is not None]

    async def get(self, user_id: UserId, token: UUID, *, lock: bool = False) -> ChangeRecord | None:
        c = space_changes.c
        stmt = select(space_changes).where(c.id == token, c.user_id == user_id)
        row = (await self._c.execute(stmt.with_for_update() if lock else stmt)).first()
        return _record(row) if row else None

    async def mark_used(self, user_id: UserId, token: UUID, at: datetime) -> None:
        c = space_changes.c
        await self._c.execute(
            update(space_changes).where(c.id == token, c.user_id == user_id).values(used_at=at)
        )

    async def prune(self, user_id: UserId, before: datetime) -> None:
        c = space_changes.c
        await self._c.execute(
            delete(space_changes).where(c.user_id == user_id, c.created_at < before)
        )
