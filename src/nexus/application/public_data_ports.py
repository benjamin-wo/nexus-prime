"""Storage interfaces for public rates, search results and shared reference data."""

from datetime import date, datetime
from typing import Any, Protocol
from uuid import UUID

from nexus.application.fx import Rate


class RateRepository(Protocol):
    """Exchange rates already looked up, shared by all users (public reference data)."""

    async def stored_rate(self, base: str, quote: str, day: date) -> Rate | None: ...
    async def latest_rate_on_or_before(self, base: str, quote: str, on: date) -> Rate | None:
        """The newest kept rate for the pair published on or before ``on``, whichever day
        it was asked for; never a later one."""
        ...

    async def save_rate(self, day: date, rate: Rate) -> None:
        """Keep ``rate`` as the answer for ``day``; a rate already kept stays."""
        ...


class WebRepository(Protocol):
    """Web search answers kept for a while, and the credits used each month, shared by
    all users: the pages are public and the questions carry nothing of the user's."""

    async def cached(self, key: str, now: datetime) -> dict[str, Any] | None: ...
    async def keep(
        self, key: str, body: dict[str, Any], expires_at: datetime, now: datetime
    ) -> None: ...
    async def credits(self, month: date) -> dict[str, int]:
        """Credits used in ``month`` (its first day), by product."""
        ...

    async def add_credits(self, month: date, product: str, credits: int) -> None: ...
    async def reserve_serp(
        self, month: date, monthly_cap: int, user_id: UUID | None, day: date, daily_cap: int
    ) -> str:
        """Count one SerpApi search before it is made: "ok", "day" (the user's limit for the
        day is reached) or "month" (the app's); the last two count nothing. Atomic:
        searches at the same moment never pass a cap. The caller commits only on "ok"."""
        ...


class ExternalCacheRepository(Protocol):
    """Answers from outside services kept for a while, shared by all users: the key is a
    hash of what was asked and the value only the answer."""

    async def cached_values(self, keys: list[str], now: datetime) -> dict[str, Any]:
        """The unexpired values for a batch of cache keys."""
        ...

    async def cached(self, key: str, now: datetime) -> tuple[Any, datetime] | None:
        """The answer kept under ``key`` and when it goes stale, unless it already has."""
        ...

    async def keep(
        self, key: str, kind: str, value: Any, expires_at: datetime, now: datetime
    ) -> None:
        """Keep ``value`` until ``expires_at`` (replacing any older answer), and remove
        some answers that went stale before ``now``."""
        ...
