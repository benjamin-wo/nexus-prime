"""Spending per paying wallet (``transactions.paid_with_wallet_id``) on one connection."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import Date, cast, func, select
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application.ports import DayTotal
from nexus.domain.ledger import Direction, TransactionStatus, UserId
from nexus.domain.money import Money
from nexus.infra.db.tables import transactions


class SqlCardSpendRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self._db = connection

    async def paid_with_by_wallet_day(
        self, user_id: UserId, start: datetime, end: datetime, timezone: str
    ) -> list[tuple[UUID | None, DayTotal]]:
        """What ``paid_with_by_day`` gives for one wallet, for every wallet at once (and for
        the expenses with none noted), with the same conditions."""
        t = transactions.c
        day = cast(func.timezone(timezone, t.occurred_at), Date)
        rows = await self._db.execute(
            select(t.paid_with_wallet_id, day, t.currency, func.sum(t.amount), func.count())
            .where(
                t.user_id == user_id,
                t.deleted_at.is_(None),
                t.status == TransactionStatus.CONFIRMED.value,
                t.occurred_at >= start,
                t.occurred_at < end,
                t.direction == Direction.OUT.value,
            )
            .group_by(t.paid_with_wallet_id, day, t.currency)
            .order_by(day)
        )
        return [
            (wallet_id, DayTotal(Direction.OUT, None, None, on, Money(total, currency), count))
            for wallet_id, on, currency, total, count in rows
        ]
