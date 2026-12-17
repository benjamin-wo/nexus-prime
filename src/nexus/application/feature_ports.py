"""The seam for per-user feature switches.

Kept apart from ``ports.py`` (at its size limit, tests/unit/test_module_size.py): the unit of
work the app uses (``SqlUnitOfWork``) has a ``features`` repository, and ``FeatureUnitOfWork``
names it for the code that needs it.
"""

from datetime import datetime
from typing import Protocol

from nexus.application.ports import UnitOfWork
from nexus.domain.ledger import UserId


class FeatureRepository(Protocol):
    async def get(self, user_id: UserId, feature: str) -> bool | None:
        """Whether the user has ``feature`` on; None when they have no row for it."""
        ...

    async def set(
        self, user_id: UserId, feature: str, *, enabled: bool, set_by: str, at: datetime
    ) -> None:
        """Turn the feature on or off for the user, replacing any row."""
        ...

    async def seed(
        self, user_id: UserId, feature: str, *, enabled: bool, set_by: str, at: datetime
    ) -> bool:
        """Write the row only if there is none; True if it was written."""
        ...


class FeatureUnitOfWork(UnitOfWork, Protocol):
    @property
    def features(self) -> FeatureRepository: ...
