"""PostgreSQL storage for the daily cap on spoken replies: characters per user and day."""

from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import delete, func, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.infra.db.tables import speech_characters

# Days kept before this user's older rows are tidied away; only today's is ever read.
_KEEP_DAYS = 7


class SqlSpeechRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self._c = connection

    async def reserve(self, user_id: UUID, day: date, characters: int, daily_cap: int) -> bool:
        """Count ``characters`` against the user's ``day`` if they fit under ``daily_cap``;
        False (nothing counted) if they don't. One INSERT ... ON CONFLICT DO UPDATE that adds
        only while the total stays within the cap, so two sentences asked for at once can't
        pass it together: the second waits on the row lock and sees the first's count."""
        if characters > daily_cap:
            return False
        sc = speech_characters.c
        mine = pg_insert(speech_characters).values(user_id=user_id, day=day, characters=characters)
        counted = await self._c.execute(
            mine.on_conflict_do_update(
                index_elements=[sc.user_id, sc.day],
                set_={"characters": sc.characters + characters},
                where=sc.characters + characters <= daily_cap,
            ).returning(sc.characters)
        )
        if counted.first() is None:
            return False
        # Old days are of no use: tidy up this user's own.
        await self._c.execute(
            delete(speech_characters).where(
                sc.user_id == user_id, sc.day < day - timedelta(days=_KEEP_DAYS)
            )
        )
        return True

    async def release(self, user_id: UUID, day: date, characters: int) -> None:
        """Give back characters counted for speech that was never made."""
        sc = speech_characters.c
        await self._c.execute(
            update(speech_characters)
            .where(sc.user_id == user_id, sc.day == day)
            .values(characters=func.greatest(sc.characters - characters, 0))
        )
