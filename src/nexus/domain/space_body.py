"""Which measures on a space are about the user's body, and which of them aim to lose (ADR 0009,
decision 7). Pure functions, no I/O.

Health will not set a weight-loss goal for someone under 18, below a BMI of 18.5, with an unknown
age or BMI, or with an eating-disorder history (``domain/health_safety.weight_loss_allowed``).
A space is another place a person can put such a goal, so the same gates apply there; this module
only *recognises* the goal, and ``application/space_body`` applies the gates.

A measure is **about the body** when it is a plain number (not a time, a count, or money) and:

- its label says so: weight, body fat, BMI, waist, hips, belly, girth; or
- it is counted in kilograms, pounds or stone on a space that tracks the body.

Whatever else the label says can rule it out: lifts and gear (a squat, a barbell), luggage and
parcels, a pet, a child, food and what is eaten. "Bench press weight", "luggage weight" and
"dog weight" are therefore not the user's body. A time or distance, a count of things and an
amount of money are never about the body, whatever they are called ("run 5k under 25 minutes").

A body measure's target **aims to lose** when:

1. it is marked lower-is-better; or
2. its latest result (or, for a weight in kilograms, pounds or stone, the user's latest weigh-in in
   Health) is above the target; or
3. nothing says which way it should go (no direction, no result to compare, no weigh-in): this
   is read as a loss, because the gates must not be passed by leaving the direction out.

A target above where the person is, or marked higher-is-better with nothing above it, is a gain,
and a gain or "keep it here" is not gated, as in Health.
"""

import re
from collections.abc import Iterable, Sequence
from decimal import Decimal
from uuid import UUID

from nexus.domain.spaces import Better, Item, ItemData, MeasureData, ResultData, UnitKind

_BODY_WORDS = re.compile(
    r"\b(?:weights?|weigh(?:ing|-?ins?)?|body ?weight|body ?fat|body mass|bmi|waist(?:line)?|"
    r"hips?|belly|girth|body ?composition|fat ?(?:percent(?:age)?|%))\b|\bfat\b",
    re.IGNORECASE,
)
_NOT_THE_BODY = re.compile(
    r"\b(?:luggage|baggage|suitcase|bags?|backpack|rucksack|parcel|package|cargo|car|truck|bike|"
    r"laptop|pets?|dogs?|cats?|puppy|kitten|baby|child|children|kids?|infant|horse|"
    r"barbell|dumbbells?|kettlebells?|bench|squats?|deadlifts?|press|lift(?:s|ed|ing)?|curls?|"
    r"snatch|clean|plates?|rack|reps?|sets?|volume|load|carry|"
    r"intake|diet|dietary|meals?|food|eat|eaten|calories?|kcal|protein|carbs?|sugar|salt|"
    r"saturated|trans|oil|butter|flour|rice|produce|catch)\b",
    re.IGNORECASE,
)
# Foods and what is eaten: not the body, but figures Health hides in numbers-free mode.
_EATEN = re.compile(
    r"\b(?:calor(?:ie|ies)|kcal|macros?|protein|carbs?|carbohydrates?|fibre|fiber|sugar|"
    r"fat intake|sodium|salt|intake|diet|meals?|food)\b",
    re.IGNORECASE,
)

_KG = {"kg": Decimal(1), "kgs": Decimal(1), "kilo": Decimal(1), "kilos": Decimal(1),
       "kilogram": Decimal(1), "kilograms": Decimal(1)}  # fmt: skip
_LB = Decimal("0.45359237")
_MASS = {
    **_KG,
    **dict.fromkeys(("lb", "lbs", "pound", "pounds"), _LB),
    **dict.fromkeys(("st", "stone", "stones"), Decimal("6.35029318")),
}
_BODY_UNITS = frozenset({"%", "cm", "in", "inch", "inches", "bmi"})


def _label_unit(measure: MeasureData) -> str:
    return " ".join((measure.unit_label or "").casefold().split())


def to_kg(value: Decimal, measure: MeasureData) -> Decimal | None:
    """``value`` of a weight in kilograms, pounds or stone as kilograms; ``None`` for any other
    unit."""
    factor = _MASS.get(_label_unit(measure))
    return None if factor is None else value * factor


def about_the_body(measure: MeasureData, *, tracks_body: bool) -> bool:
    """Whether a measure is a figure about the user's own body (see the module note)."""
    if measure.unit is not UnitKind.NUMBER or measure.is_time:
        return False
    label = measure.label
    if _NOT_THE_BODY.search(label):
        return False
    if _BODY_WORDS.search(label):
        return True
    return tracks_body and _label_unit(measure) in _MASS


def about_what_is_eaten(measure: MeasureData, *, tracks_body: bool) -> bool:
    """A figure Health hides in numbers-free mode that is not the body: calories, macros."""
    if not tracks_body or measure.unit is UnitKind.DISTANCE_TIME or measure.is_time:
        return False
    return bool(_EATEN.search(measure.label)) or _label_unit(measure) in {"kcal", "cal", "calories"}


def hidden_ids(pairs: Iterable[tuple[UUID, ItemData]], *, tracks_body: bool) -> frozenset[UUID]:
    """The ids of the measures whose figures Health keeps back in numbers-free mode (the body,
    and calories and macros on a space that tracks the body), and of their results. ``pairs``:
    each item's id and data."""
    found = list(pairs)
    measures = {
        ident
        for ident, data in found
        if isinstance(data, MeasureData)
        and (
            about_the_body(data, tracks_body=tracks_body)
            or about_what_is_eaten(data, tracks_body=tracks_body)
        )
    }
    results = {
        ident for ident, d in found if isinstance(d, ResultData) and d.measure_id in measures
    }
    return frozenset(measures | results)


def figure_ids(items: Sequence[Item], *, tracks_body: bool) -> frozenset[UUID]:
    """``hidden_ids`` of a space's items."""
    return hidden_ids(((i.id, i.data) for i in items), tracks_body=tracks_body)


def latest_result(measure_id: UUID, results: Iterable[ResultData]) -> ResultData | None:
    """The measure's latest result by date (the later one given on a tie)."""
    latest: ResultData | None = None
    for r in results:
        if r.measure_id == measure_id and (latest is None or r.on >= latest.on):
            latest = r
    return latest


def aims_to_lose(
    measure: MeasureData,
    latest: ResultData | None,
    health_kg: Decimal | None,
) -> bool:
    """Whether the target of a body measure aims to lose (rules 1 to 3 of the module note).
    ``latest``: its latest result; ``health_kg``: the user's latest weigh-in in Health."""
    if measure.target is None:
        return False
    if measure.better is Better.LOWER:
        return True
    if latest is not None:
        return measure.target < latest.value
    if health_kg is not None and _label_unit(measure) in _MASS:
        target_kg = to_kg(measure.target, measure)
        return target_kg is not None and target_kg < health_kg
    return measure.better is not Better.HIGHER


def kg_of_latest(measure: MeasureData, latest: ResultData | None) -> Decimal | None:
    """The latest result of a weight, as kilograms."""
    return None if latest is None else to_kg(latest.value, measure)
