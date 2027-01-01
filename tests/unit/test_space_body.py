"""Which measures are about the body, and which targets aim to lose. Made-up data."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from nexus.domain.space_body import (
    about_the_body,
    about_what_is_eaten,
    aims_to_lose,
    figure_ids,
    latest_result,
    to_kg,
)
from nexus.domain.spaces import Item, MeasureData, ResultData

D = Decimal
NOW = datetime(2026, 9, 28, 4, 0, tzinfo=UTC)


def number(label: str, unit: str | None = None, **more: object) -> MeasureData:
    raw: dict[str, object] = {"kind": "measure", "label": label, "unit": "number", **more}
    if unit:
        raw["unit_label"] = unit
    return MeasureData.model_validate(raw)


@pytest.mark.parametrize(
    ("label", "unit", "tracks", "expected"),
    [
        ("Weight", "kg", True, True),
        ("Weight", "kg", False, True),  # the label says it
        ("Weight", None, False, True),
        ("My weight", "lb", False, True),
        ("Body weight", "kgs", True, True),
        ("Body fat", "%", True, True),
        ("Waist", "cm", True, True),
        ("Hips", "in", False, True),
        ("BMI", None, False, True),
        ("Morning weigh-in", "kg", True, True),
        ("Tracker", "kg", True, True),  # in kilograms on a space that tracks the body
        ("Tracker", "kg", False, False),
        ("Flour", "kg", False, False),
        ("Bench press weight", "kg", True, False),
        ("Squat", "kg", True, False),
        ("Barbell weight", "kg", False, False),
        ("Luggage weight", "kg", False, False),
        ("Parcel weight", "kg", False, False),
        ("Dog weight", "kg", True, False),
        ("Cat's weight", "kg", False, False),
        ("Baby weight", "kg", True, False),
        ("Fat intake", "g", True, False),
        ("Savings rate", "%", False, False),
        ("Hours slept", "hours", True, False),
        ("Push-ups", None, True, False),
    ],
)
def test_a_measure_is_about_the_body_by_its_words_and_unit(
    label: str, unit: str | None, tracks: bool, expected: bool
) -> None:
    assert about_the_body(number(label, unit), tracks_body=tracks) is expected


def test_a_time_a_count_and_money_are_never_the_body() -> None:
    clock = MeasureData.model_validate(
        {"kind": "measure", "label": "Weight run", "unit": "distance_time", "distance_m": 5000}
    )
    counted = MeasureData.model_validate(
        {"kind": "measure", "label": "Weight", "unit": "count", "adds_up": True}
    )
    money = MeasureData.model_validate(
        {"kind": "measure", "label": "Weight", "unit": "amount", "currency": "SGD", "adds_up": True}
    )
    plank = number("Waist plank", "s")
    for m in (clock, counted, money, plank):
        assert not about_the_body(m, tracks_body=True)


@pytest.mark.parametrize(
    ("label", "unit", "expected"),
    [
        ("Calories", "kcal", True),
        ("Protein", "g", True),
        ("Carbs", "g", True),
        ("Macros", None, True),
        ("Daily intake", "kcal", True),
        ("Steps", None, False),
        ("Reading", "hours", False),
    ],
)
def test_what_is_eaten_is_a_figure_health_hides_too(
    label: str, unit: str | None, expected: bool
) -> None:
    assert about_what_is_eaten(number(label, unit), tracks_body=True) is expected
    assert not about_what_is_eaten(number(label, unit), tracks_body=False)


def test_weights_convert_to_kilograms() -> None:
    assert to_kg(D(10), number("Weight", "kg")) == D(10)
    assert to_kg(D(100), number("Weight", "lb")) == D("45.359237")
    assert to_kg(D(10), number("Weight", "stone")) == D("63.5029318")
    assert to_kg(D(10), number("Waist", "cm")) is None
    assert to_kg(D(10), number("Weight")) is None


def result(measure: object, value: str, day: int) -> ResultData:
    return ResultData.model_validate(
        {"kind": "result", "measure_id": measure, "value": value, "on": date(2026, 9, day)}
    )


def test_the_latest_result_is_by_date() -> None:
    mid = uuid4()
    rs = [
        result(mid, "50", 3),
        result(mid, "48", 9),
        result(mid, "49", 5),
        result(uuid4(), "1", 20),
    ]
    latest = latest_result(mid, rs)
    assert latest is not None and latest.value == D(48)
    assert latest_result(uuid4(), rs) is None


@pytest.mark.parametrize(
    ("better", "target", "latest", "health_kg", "loss"),
    [
        ("lower", "42", None, None, True),  # said so
        ("lower", "60", "55", None, True),  # said so, whatever the figures
        (None, "42", "48", None, True),  # below where they are
        (None, "60", "48", None, False),  # above: a gain
        (None, "48", "48", None, False),  # keep it here
        ("higher", "42", "48", None, True),  # contradicts itself: the lower figure counts
        ("higher", "60", None, None, False),  # a gain, nothing below it
        (None, "42", None, "48", True),  # below the weigh-in in Health
        (None, "60", None, "48", False),
        (None, "42", None, None, True),  # nothing says which way: read as a loss
    ],
)
def test_a_target_aims_to_lose_by_direction_then_by_figures(
    better: str | None, target: str, latest: str | None, health_kg: str | None, loss: bool
) -> None:
    mid = uuid4()
    extra: dict[str, object] = {"target": target}
    if better:
        extra["better"] = better
    m = number("Weight", "kg", **extra)
    last = result(mid, latest, 9) if latest else None
    kg = D(health_kg) if health_kg else None
    assert aims_to_lose(m, last, kg) is loss


def test_no_target_is_no_loss_target() -> None:
    assert not aims_to_lose(number("Weight", "kg"), None, None)


def test_pounds_are_compared_in_kilograms_with_a_weigh_in() -> None:
    # 100 lb is 45.4 kg: below a 60 kg weigh-in; 150 lb is 68 kg: above it
    assert aims_to_lose(number("Weight", "lb", target="100"), None, D(60))
    assert not aims_to_lose(number("Weight", "lb", target="150"), None, D(60))


def item(data: object) -> Item:
    return Item(uuid4(), uuid4(), 0, data, NOW, NOW)  # type: ignore[arg-type]


def test_figure_ids_are_the_body_measures_and_their_results_only() -> None:
    weight = item(number("Weight", "kg", target="42"))
    plank = item(number("Plank", "s"))
    kcal = item(number("Calories", "kcal"))
    mine = item(result(weight.id, "48", 9))
    other = item(result(plank.id, "60", 9))
    found = figure_ids([weight, plank, kcal, mine, other], tracks_body=True)
    assert found == {weight.id, kcal.id, mine.id}
    assert figure_ids([weight, plank, kcal, mine, other], tracks_body=False) == {weight.id, mine.id}
