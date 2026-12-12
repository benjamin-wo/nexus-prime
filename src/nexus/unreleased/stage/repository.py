"""Storage for the Stage demo's screens and telemetry.

``PgStageStore`` runs every call in one transaction that names its user (``app.user_id``), so
row-level security shows and accepts only that user's rows even if a query forgot the filter.
``InMemoryStageStore`` is the same protocol on dicts, for unit tests and for running without a
database.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Row, func, insert, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from nexus.agent.stage_views import kind_for_template
from nexus.domain.ledger import UserId
from nexus.infra.db.stage_tables import stage_events, stage_screens
from nexus.unreleased.stage.schemas import StageScreen, StageSummary, VoiceAnchor


def _screen(row: Row[Any]) -> StageScreen:
    return StageScreen(
        screen_id=row.id,
        template=row.template,
        kind=kind_for_template(row.template),
        title=row.title,
        glasses_chip=row.glasses_chip,
        crumb=row.crumb,
        anchors=[VoiceAnchor.model_validate(a) for a in row.anchors],
        payload=row.payload,
        pinned=row.pinned,
        created_at=row.created_at,
    )


def _summary(screen: StageScreen) -> StageSummary:
    return StageSummary(
        screen_id=screen.screen_id,
        template=screen.template,
        kind=screen.kind if screen.kind is not None else kind_for_template(screen.template),
        title=screen.title,
        crumb=screen.crumb,
        pinned=screen.pinned,
        created_at=screen.created_at,
    )


class PgStageStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    @asynccontextmanager
    async def _as(self, user_id: UserId) -> AsyncIterator[AsyncConnection]:
        """One transaction for ``user_id`` (row-level security), committed on success."""
        async with self._engine.connect() as db:
            async with db.begin():
                await db.execute(
                    text("SELECT set_config('app.user_id', :id, true)"), {"id": str(user_id)}
                )
                yield db

    async def active(self, user_id: UserId) -> StageScreen | None:
        s = stage_screens.c
        async with self._as(user_id) as db:
            row = (
                await db.execute(
                    select(stage_screens).where(s.user_id == user_id, s.is_active.is_(True))
                )
            ).first()
        return _screen(row) if row else None

    async def recent(self, user_id: UserId, limit: int = 15) -> list[StageSummary]:
        s = stage_screens.c
        async with self._as(user_id) as db:
            rows = await db.execute(
                select(stage_screens)
                .where(s.user_id == user_id)
                .order_by(s.pinned.desc(), s.updated_at.desc(), s.id)
                .limit(limit)
            )
            return [_summary(_screen(r)) for r in rows]

    async def get(self, user_id: UserId, screen_id: str) -> StageScreen | None:
        s = stage_screens.c
        async with self._as(user_id) as db:
            row = (
                await db.execute(
                    select(stage_screens).where(s.user_id == user_id, s.id == screen_id)
                )
            ).first()
        return _screen(row) if row else None

    async def save(self, user_id: UserId, screen: StageScreen, *, active: bool = True) -> None:
        s = stage_screens.c
        values: dict[str, Any] = {
            "id": screen.screen_id,
            "user_id": user_id,
            "template": screen.template,
            "title": screen.title,
            "glasses_chip": screen.glasses_chip,
            "crumb": screen.crumb,
            "anchors": [a.model_dump(mode="json") for a in screen.anchors],
            "payload": screen.payload,
            "pinned": screen.pinned,
            "created_at": screen.created_at,
        }
        async with self._as(user_id) as db:
            if active:  # at most one active screen: the partial unique index insists
                await db.execute(
                    update(stage_screens)
                    .where(s.user_id == user_id, s.is_active.is_(True), s.id != screen.screen_id)
                    .values(is_active=False)
                )
            insert_ = pg_insert(stage_screens).values(**values, is_active=active)
            await db.execute(
                insert_.on_conflict_do_update(
                    index_elements=[s.id, s.user_id],
                    set_={
                        **{k: insert_.excluded[k] for k in values if k not in {"id", "user_id"}},
                        "is_active": insert_.excluded.is_active if active else s.is_active,
                        "updated_at": func.now(),
                    },
                )
            )

    async def set_pinned(self, user_id: UserId, screen_id: str, pinned: bool) -> bool:
        s = stage_screens.c
        async with self._as(user_id) as db:
            done = await db.execute(
                update(stage_screens)
                .where(s.user_id == user_id, s.id == screen_id)
                .values(pinned=pinned)  # a pin is not an edit: the order of recent stays
            )
        return done.rowcount > 0

    async def dismiss(self, user_id: UserId, screen_id: str) -> None:
        s = stage_screens.c
        async with self._as(user_id) as db:
            await db.execute(
                update(stage_screens)
                .where(s.user_id == user_id, s.id == screen_id, s.is_active.is_(True))
                .values(is_active=False)
            )

    async def log_event(
        self, user_id: UserId, screen_id: str, event: str, dwell_ms: int | None
    ) -> None:
        s = stage_screens.c
        async with self._as(user_id) as db:
            known = (
                await db.execute(select(s.id).where(s.user_id == user_id, s.id == screen_id))
            ).first()
            if known is None:  # telemetry for a screen that is gone is dropped, not an error
                return
            await db.execute(
                insert(stage_events).values(
                    user_id=user_id, screen_id=screen_id, event=event, dwell_ms=dwell_ms
                )
            )


@dataclass(slots=True)
class _Row:
    screen: StageScreen
    active: bool
    updated_at: datetime
    seq: int


@dataclass(frozen=True, slots=True)
class LoggedEvent:
    screen_id: str
    event: str
    dwell_ms: int | None


class InMemoryStageStore:
    """The same behaviour as ``PgStageStore``, per user, in dicts."""

    def __init__(self) -> None:
        self._rows: dict[UserId, dict[str, _Row]] = {}
        self.events: dict[UserId, list[LoggedEvent]] = {}
        self._seq = 0

    def _tick(self) -> tuple[datetime, int]:
        self._seq += 1
        return datetime.now(UTC), self._seq

    def _of(self, user_id: UserId) -> dict[str, _Row]:
        return self._rows.setdefault(user_id, {})

    async def active(self, user_id: UserId) -> StageScreen | None:
        for row in self._of(user_id).values():
            if row.active:
                return row.screen.model_copy(deep=True)
        return None

    async def recent(self, user_id: UserId, limit: int = 15) -> list[StageSummary]:
        rows = sorted(self._of(user_id).values(), key=lambda r: (r.updated_at, r.seq), reverse=True)
        rows.sort(key=lambda r: not r.screen.pinned)  # stable: pinned first, newest first
        return [_summary(r.screen) for r in rows[:limit]]

    async def get(self, user_id: UserId, screen_id: str) -> StageScreen | None:
        row = self._of(user_id).get(screen_id)
        return row.screen.model_copy(deep=True) if row else None

    async def save(self, user_id: UserId, screen: StageScreen, *, active: bool = True) -> None:
        rows = self._of(user_id)
        if active:
            for other in rows.values():
                other.active = False
        before = rows.get(screen.screen_id)
        at, seq = self._tick()
        rows[screen.screen_id] = _Row(
            screen.model_copy(deep=True),
            active if (active or before is None) else before.active,
            at,
            seq,
        )

    async def set_pinned(self, user_id: UserId, screen_id: str, pinned: bool) -> bool:
        row = self._of(user_id).get(screen_id)
        if row is None:
            return False
        row.screen = row.screen.model_copy(update={"pinned": pinned})
        return True

    async def dismiss(self, user_id: UserId, screen_id: str) -> None:
        row = self._of(user_id).get(screen_id)
        if row is not None:
            row.active = False

    async def log_event(
        self, user_id: UserId, screen_id: str, event: str, dwell_ms: int | None
    ) -> None:
        if screen_id in self._of(user_id):
            self.events.setdefault(user_id, []).append(LoggedEvent(screen_id, event, dwell_ms))
