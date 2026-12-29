"""What the chat's suggestions remember (``space_suggestions``, migration 0096) on one connection.

Row-level security shows each user only their own rows. Nothing here ever holds what the user
said: see ``application.space_suggestions``.
"""

from collections.abc import Collection
from datetime import datetime
from typing import Any

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application.space_suggestion_ports import NEVER, NOT_NOW, OFF, SHOWN, Mark
from nexus.domain.ledger import UserId
from nexus.infra.db.space_tables import space_suggestions

_T = space_suggestions.c


def _mark(row: Any) -> Mark:
    return Mark(
        id=row.id,
        user_id=UserId(row.user_id),
        kind=row.kind,
        created_at=row.created_at,
        space_id=row.space_id,
        subject=row.subject,
        until=row.until,
    )


class SqlSpaceSuggestionRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self._c = connection

    async def add(self, mark: Mark) -> None:
        stmt = pg_insert(space_suggestions).values(
            id=mark.id,
            user_id=mark.user_id,
            kind=mark.kind,
            space_id=mark.space_id,
            subject=mark.subject,
            until=mark.until,
            created_at=mark.created_at,
        )
        if mark.kind == SHOWN:
            await self._c.execute(stmt)
            return
        # ``never`` and ``off`` happen once; ``not_now`` again moves its end.
        where = (
            _T.space_id.is_not(None)
            if mark.space_id is not None
            else (_T.subject.is_not(None) if mark.subject is not None else _T.kind == OFF)
        )
        await self._c.execute(
            stmt.on_conflict_do_update(
                index_elements=[_T.user_id, _T.kind, *self._target(mark)],
                index_where=where,
                set_={"until": mark.until},
            )
            if mark.kind == NOT_NOW
            else stmt.on_conflict_do_nothing()
        )

    @staticmethod
    def _target(mark: Mark) -> list[Any]:
        if mark.space_id is not None:
            return [_T.space_id]
        return [_T.subject] if mark.subject is not None else []

    async def live(self, user_id: UserId, now: datetime) -> list[Mark]:
        rows = await self._c.execute(
            select(space_suggestions)
            .where(
                _T.user_id == user_id,
                or_(
                    _T.kind.in_([NEVER, OFF]),
                    and_(_T.kind == NOT_NOW, _T.until > now),
                ),
            )
            .order_by(_T.created_at)
        )
        return [_mark(r) for r in rows]

    async def shown_since(self, user_id: UserId, since: datetime) -> int:
        n = (
            await self._c.execute(
                select(func.count())
                .select_from(space_suggestions)
                .where(_T.user_id == user_id, _T.kind == SHOWN, _T.created_at >= since)
            )
        ).scalar_one()
        return int(n)

    async def remove(self, user_id: UserId, kinds: Collection[str]) -> int:
        result = await self._c.execute(
            delete(space_suggestions).where(_T.user_id == user_id, _T.kind.in_(list(kinds)))
        )
        return int(result.rowcount or 0)

    async def prune(self, user_id: UserId, before: datetime) -> None:
        await self._c.execute(
            delete(space_suggestions).where(
                _T.user_id == user_id,
                or_(
                    and_(_T.kind == SHOWN, _T.created_at < before),
                    and_(_T.kind == NOT_NOW, _T.until <= before),
                ),
            )
        )
