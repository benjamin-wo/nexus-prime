"""Only public currency pairs and explicitly supplied cities enter the worker."""

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import Date, cast, func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.domain.ledger import UserId
from nexus.domain.trips import DayWatch, RateWatch
from nexus.infra.db.tables import trips, users


class RadarQueries:
    _db: AsyncConnection

    async def set_rate_watch(
        self, user_id: UserId, trip_id: UUID, watch: RateWatch | None, today: date
    ) -> bool:
        stmt = update(trips).where(trips.c.user_id == user_id, trips.c.id == trip_id)
        if watch:
            stmt = stmt.where(
                trips.c.currency == watch.amount.currency,
                trips.c.home_currency == watch.ceiling.currency,
                trips.c.end_on >= today,
            )
        result = await self._db.execute(
            stmt.values(
                watch_amount=watch.amount.amount if watch else None,
                watch_ceiling=watch.ceiling.amount if watch else None,
            )
        )
        return bool(result.rowcount)

    async def watched_pairs(self, now: datetime) -> list[tuple[str, str]]:
        rows = await self._db.execute(
            select(trips.c.currency, trips.c.home_currency)
            .join(users, users.c.id == trips.c.user_id)
            .where(
                trips.c.watch_amount.is_not(None),
                trips.c.end_on >= cast(func.timezone(users.c.timezone, now), Date),
                trips.c.home_currency == users.c.home_currency,
                users.c.demo_expires_at.is_(None),
            )
            .distinct()
        )
        return [(row.currency, row.home_currency) for row in rows]

    async def set_day_watch(
        self, user_id: UserId, trip_id: UUID, watch: DayWatch | None, today: date
    ) -> bool:
        stmt = update(trips).where(trips.c.user_id == user_id, trips.c.id == trip_id)
        if watch:
            if watch.day < today:
                return False
            stmt = stmt.where(trips.c.start_on <= watch.day, trips.c.end_on >= watch.day)
        result = await self._db.execute(
            stmt.values(
                watch_day=watch.day if watch else None,
                watch_city=watch.city if watch else None,
                family_start=watch.start if watch else None,
                family_end=watch.end if watch else None,
            )
        )
        return bool(result.rowcount)

    async def watched_cities(self, now: datetime) -> list[str]:
        today = cast(func.timezone(users.c.timezone, now), Date)
        rows = await self._db.execute(
            select(trips.c.watch_city)
            .join(users, users.c.id == trips.c.user_id)
            .where(
                trips.c.watch_city.is_not(None),
                trips.c.watch_day.between(today, today + 2),
                trips.c.watch_day.between(trips.c.start_on, trips.c.end_on),
                users.c.demo_expires_at.is_(None),
            )
            .distinct()
        )
        return [row.watch_city for row in rows]
