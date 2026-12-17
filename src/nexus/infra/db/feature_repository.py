"""Per-user feature switches (``user_features``) on one connection."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.domain.ledger import UserId
from nexus.infra.db.feature_tables import user_features


class SqlFeatureRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self._c = connection

    async def get(self, user_id: UserId, feature: str) -> bool | None:
        """Whether the user has ``feature`` on; None when they have no row for it."""
        f = user_features.c
        return (
            await self._c.execute(
                select(f.enabled).where(f.user_id == user_id, f.feature == feature)
            )
        ).scalar_one_or_none()

    async def set(
        self, user_id: UserId, feature: str, *, enabled: bool, set_by: str, at: datetime
    ) -> None:
        """Turn the feature on or off for the user, replacing any row."""
        stmt = pg_insert(user_features).values(
            user_id=user_id, feature=feature, enabled=enabled, set_by=set_by, set_at=at
        )
        await self._c.execute(
            stmt.on_conflict_do_update(
                index_elements=[user_features.c.user_id, user_features.c.feature],
                set_={"enabled": enabled, "set_by": set_by, "set_at": at},
            )
        )

    async def seed(
        self, user_id: UserId, feature: str, *, enabled: bool, set_by: str, at: datetime
    ) -> bool:
        """Write the row only if there is none, so a row someone changed since stays as it is.
        True if it was written."""
        stmt = (
            pg_insert(user_features)
            .values(user_id=user_id, feature=feature, enabled=enabled, set_by=set_by, set_at=at)
            .on_conflict_do_nothing(
                index_elements=[user_features.c.user_id, user_features.c.feature]
            )
            .returning(user_features.c.user_id)
        )
        return (await self._c.execute(stmt)).first() is not None
