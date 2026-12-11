"""Stage speech caps read today's spend from model_costs: this user, this feature, today only."""

from datetime import UTC, date, datetime
from decimal import Decimal

from sqlalchemy import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.domain.ledger import UserId
from nexus.infra.db.tables import model_costs
from nexus.unreleased.stage.spend import STAGE_STT_FEATURE, STAGE_TTS_FEATURE, PgSpeechSpend

TODAY = date(2026, 12, 12)


async def test_spent_today_counts_only_this_user_feature_and_day(
    engine: AsyncEngine, alice: UserId, bob: UserId
) -> None:
    rows = [
        (TODAY, alice, STAGE_STT_FEATURE, "m1", "0.40"),
        (TODAY, alice, STAGE_STT_FEATURE, "m2", "0.35"),
        (TODAY, alice, STAGE_TTS_FEATURE, "m1", "0.90"),  # other feature
        (TODAY, alice, "chat", "m1", "5.00"),  # the rest of the app
        (TODAY, bob, STAGE_STT_FEATURE, "m1", "3.00"),  # other user
        (date(2026, 12, 11), alice, STAGE_STT_FEATURE, "m1", "2.00"),  # yesterday
    ]
    async with engine.begin() as db:
        await db.execute(
            insert(model_costs),
            [
                {"day": d, "user_id": u, "feature": f, "model": m, "calls": 1, "cost_usd": c}
                for d, u, f, m, c in rows
            ],
        )
    spend = PgSpeechSpend(engine, clock=lambda: datetime(2026, 12, 12, 23, 59, tzinfo=UTC))
    assert await spend.spent_today(alice, STAGE_STT_FEATURE) == Decimal("0.75")
    assert await spend.spent_today(alice, STAGE_TTS_FEATURE) == Decimal("0.90")
    assert await spend.spent_today(bob, STAGE_TTS_FEATURE) == Decimal("0")
