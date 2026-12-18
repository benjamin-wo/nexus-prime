"""Owner-scoped watch mutations and public inputs for the refresh worker."""

from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from nexus.domain.ledger import UserId
from nexus.domain.trips import DayWatch, RateWatch


class RadarRepository(Protocol):
    async def set_rate_watch(
        self, user_id: UserId, trip_id: UUID, watch: RateWatch | None, today: date
    ) -> bool: ...

    async def watched_pairs(self, now: datetime) -> list[tuple[str, str]]:
        """Distinct public currency pairs across active non-demo watches."""
        ...

    async def set_day_watch(
        self, user_id: UserId, trip_id: UUID, watch: DayWatch | None, today: date
    ) -> bool: ...

    async def watched_cities(self, now: datetime) -> list[str]: ...
