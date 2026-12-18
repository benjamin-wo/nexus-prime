from datetime import UTC, datetime, timedelta
from decimal import Decimal

from nexus.application.fx import Rate
from nexus.application.radar import evaluate
from nexus.domain.money import Money
from nexus.domain.trips import RateWatch

NOW = datetime(2026, 9, 28, 8, tzinfo=UTC)
WATCH = RateWatch(Money.of(10000, "JPY"), Money.of(90, "SGD"))


def test_reference_cost_uses_home_precision_and_includes_the_limit() -> None:
    friday = NOW.date() - timedelta(days=3)
    match = evaluate(WATCH, Rate("JPY", "SGD", Decimal("0.009"), friday), NOW, NOW)
    assert match and match.met and match.cost == WATCH.ceiling
    over = evaluate(WATCH, Rate("JPY", "SGD", Decimal("0.0090005"), friday), NOW, NOW)
    assert over and not over.met and over.cost == Money.of("90.01", "SGD")


def test_bad_or_stale_evidence_cannot_trigger_a_watch() -> None:
    day = NOW.date()
    for rate in (
        Rate("SGD", "JPY", Decimal("0.009"), day),
        Rate("JPY", "SGD", Decimal("0.009"), day + timedelta(days=1)),
        Rate("JPY", "SGD", Decimal("0.009"), day - timedelta(days=5)),
        Rate("JPY", "SGD", Decimal("0"), day),
        Rate("JPY", "SGD", Decimal("NaN"), day),
    ):
        assert evaluate(WATCH, rate, NOW, NOW) is None
    assert (
        evaluate(WATCH, Rate("JPY", "SGD", Decimal("0.009"), day), NOW, NOW + timedelta(hours=8))
        is None
    )
