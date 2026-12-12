"""Per-user daily spend lookup and cap check for Stage speech (ADR 0007, rule 6).

Speech-to-text (``stage.stt``) and text-to-speech (``stage.tts``) each have their own daily
per-user spend cap in USD (UTC day). ``SpeechSpend`` reads what the user has spent so far today
from ``model_costs``; ``PgSpeechSpend`` is the Postgres adapter.

Because model costs are buffered in memory by ``CostStore`` and flushed periodically to
``model_costs``, daily caps are soft and can be overshot by calls currently in flight or not
yet flushed.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Protocol

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application.clock import utcnow
from nexus.domain.ledger import UserId
from nexus.infra.db.tables import model_costs

STAGE_STT_FEATURE = "stage.stt"
STAGE_TTS_FEATURE = "stage.tts"

STT_CAP_MESSAGE = "Voice is paused for today — typing still works."


class SpeechSpend(Protocol):
    """Daily USD spend for one user and Stage speech feature (UTC day).

    Model costs are buffered before being written to ``model_costs``, so caps checked against
    this port can be overshot by calls in flight.
    """

    async def spent_today(self, user_id: UserId, feature: str) -> Decimal: ...


async def is_capped(
    spend: SpeechSpend | None,
    user_id: UserId | None,
    feature: str,
    cap_usd: Decimal | None,
) -> bool:
    """True when ``user_id`` has reached or passed ``cap_usd`` for ``feature`` today (UTC).

    ``cap_usd=None`` means no cap is configured; ``cap_usd <= 0`` disables Stage speech for
    that direction without querying ``spend``. Because model costs are buffered before being
    flushed to ``model_costs``, calls in flight can overshoot the cap slightly.
    """
    if cap_usd is None:
        return False
    if cap_usd <= 0:
        return True
    if spend is None or user_id is None:
        return False
    return await spend.spent_today(user_id, feature) >= cap_usd


class PgSpeechSpend:
    """Postgres ``SpeechSpend`` summing ``model_costs.cost_usd`` for today's UTC day.

    Runs each query in a transaction scoped to ``user_id`` (row-level security). Because
    ``CostStore`` buffers charges in memory before flushing to ``model_costs``, calls in
    flight can overshoot the cap.
    """

    def __init__(
        self,
        engine: AsyncEngine,
        *,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._engine = engine
        self._clock = clock

    async def spent_today(self, user_id: UserId, feature: str) -> Decimal:
        day = self._clock().astimezone(UTC).date()
        c = model_costs.c
        async with self._engine.connect() as db:
            async with db.begin():
                await db.execute(
                    text("SELECT set_config('app.user_id', :id, true)"),
                    {"id": str(user_id)},
                )
                total: Decimal = (
                    await db.execute(
                        select(func.coalesce(func.sum(c.cost_usd), 0)).where(
                            c.day == day,
                            c.user_id == user_id,
                            c.feature == feature,
                        )
                    )
                ).scalar_one()
        return Decimal(total)
