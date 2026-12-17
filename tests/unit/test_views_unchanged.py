"""Guardrail snapshot for the live ADR 0005 view catalog.

Proves that every currently live view keeps the exact same serialised metadata, params schema,
captions, keys, headline summaries, ``view.show`` event payload, prompt rule, non-surfacing tool
set and ``present`` tool schema while the catalog is extended additively (ADR 0007).
"""

import json
import sys
from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from nexus.agent.tools import present as present_tools
from nexus.agent.views import (
    CATALOG,
    NON_SURFACING,
    PRESENT_RULE,
    DayFacts,
    ViewKind,
    ViewParams,
    ViewRef,
    ViewSpec,
    live,
)
from nexus.domain.money import Money

FIXTURE = Path(__file__).parent / "fixtures" / "views_golden.json"

_SAMPLE_PARAMS: dict[ViewKind, tuple[Mapping[str, object], ...]] = {
    ViewKind.BUDGETS: ({"month": "2026-11"},),
    ViewKind.MONTH_OUTLOOK: (
        {"month": "2026-11"},
        {
            "month": "2027-03",
            "adjustments": [
                {"amount": "-2000", "label": "the sofa"},
                {"amount": "+4,000.50"},
            ],
        },
    ),
    ViewKind.SPENDING: (
        {"month": "2026-11"},
        {"month": "2026-11", "category_id": "cat-dining"},
    ),
    ViewKind.ENTRY: ({"transaction_id": "9c2b7d10"},),
    ViewKind.RECORDS: (
        {},
        {"exercise": "barbell_bench_press"},
    ),
    ViewKind.TODAY: (
        {},
        {"day": "2026-11-02"},
    ),
    ViewKind.WEIGHT_TREND: ({},),
    ViewKind.WORKOUT: (
        {},
        {"state": "suggested", "suggestion_id": "sugg-1"},
    ),
    ViewKind.PORTFOLIO: ({},),
    ViewKind.TRIP_BUDGET: ({"trip_id": "6f1f4a52"},),
    ViewKind.TRIP_PLAN: ({"trip_id": "6f1f4a52"},),
    ViewKind.TRIPS: ({},),
}


def _sgd(amount: str) -> Money:
    return Money(Decimal(amount), "SGD")


def _budget_status(name: str, spent: str, limit: str) -> Any:
    return SimpleNamespace(
        name=name,
        spent=_sgd(spent),
        budget=SimpleNamespace(limit=_sgd(limit)),
        remaining=_sgd(limit) - _sgd(spent),
        percent=int(Decimal(spent) * 100 // Decimal(limit)),
    )


def _holding_row(symbol: str, day_percent: str | None, price: str = "100.0000") -> Any:
    valued = SimpleNamespace(
        day_percent=None if day_percent is None else Decimal(day_percent),
        price=Money(Decimal(price), "USD"),
    )
    return SimpleNamespace(
        holding=SimpleNamespace(position=SimpleNamespace(symbol=symbol)),
        valued=valued,
    )


def _sample_result(kind: ViewKind) -> Any:
    """Build a lightweight representative use-case result for ``kind``'s summary builder."""
    match kind:
        case ViewKind.MONTH_OUTLOOK:
            return SimpleNamespace(
                status="current",
                received=_sgd("5000.00"),
                spent=_sgd("2100.50"),
                overall=_sgd("1400.00"),
                headroom=_sgd("1400.00"),
                shortfall=_sgd("0.00"),
            )
        case ViewKind.BUDGETS:
            return [
                _budget_status("Groceries", "200.00", "600.00"),
                _budget_status("Dining Out", "450.00", "400.00"),
                *(_budget_status(f"b{n}", "1.00", "100.00") for n in range(5)),
            ]
        case ViewKind.SPENDING:
            return SimpleNamespace(
                out=SimpleNamespace(total=_sgd("812.40"), count=31),
                spending_by_category=[
                    SimpleNamespace(category_name="Dining Out", total=_sgd("300.00")),
                    SimpleNamespace(category_name=None, total=_sgd("20.00")),
                ],
            )
        case ViewKind.ENTRY:
            return SimpleNamespace(
                transaction=SimpleNamespace(
                    id="9c2b7d10",
                    counterparty="Ya Kun",
                    notes=None,
                    amount=_sgd("6.80"),
                    direction=SimpleNamespace(value="out"),
                    is_deleted=False,
                ),
                category="Dining Out",
                shares=[SimpleNamespace(participant_name="Ann", share=_sgd("3.40"))],
                days_ago=0,
                day=date(2026, 11, 2),
            )
        case ViewKind.TRIP_BUDGET:
            return SimpleNamespace(
                trip=SimpleNamespace(budget=_sgd("3000.00")),
                spending=SimpleNamespace(spent=_sgd("1200.00"), left=_sgd("1800.00"), percent=40),
                to_spend=_sgd("1500.00"),
            )
        case ViewKind.TRIP_PLAN:
            return SimpleNamespace(
                trip=SimpleNamespace(
                    destination="Tokyo",
                    start=date(2027, 1, 21),
                    end=date(2027, 1, 23),
                    todos=[SimpleNamespace(done=False), SimpleNamespace(done=True)],
                ),
                bookings=[],
                today=date(2026, 12, 1),
                shared_by="Alex",
            )
        case ViewKind.TRIPS:
            # TRIPS uses ``_nothing``, which returns None for any input.
            return None
        case ViewKind.PORTFOLIO:
            unpriced = SimpleNamespace(
                holding=SimpleNamespace(position=SimpleNamespace(symbol="ZZZ")),
                valued=None,
            )
            return SimpleNamespace(
                rows=[
                    _holding_row("UP", "1.40", "50.0000"),
                    _holding_row("DOWN", "-8.23", "120.5000"),
                    unpriced,
                    _holding_row("FLAT", "0.00"),
                    _holding_row("MID", "-2.59"),
                ],
                value=_sgd("12000.00"),
                cost=_sgd("10000.00"),
                gain=_sgd("2000.00"),
                day_change=_sgd("-544.52"),
                as_of=date(2026, 9, 25),
            )
        case ViewKind.TODAY:
            food: Any = SimpleNamespace(
                day=date(2026, 9, 28),
                entries=[
                    SimpleNamespace(items=[SimpleNamespace(source_detail="ai_estimate")]),
                    SimpleNamespace(items=[SimpleNamespace(source_detail="ai_estimate")]),
                ],
                hidden=False,
                totals=SimpleNamespace(
                    point=SimpleNamespace(kcal=Decimal("1432.6"), protein_g=Decimal("71.2"))
                ),
                targets=SimpleNamespace(kcal=Decimal("2100")),
            )
            planned_workout: Any = SimpleNamespace(
                in_progress=None,
                routine=SimpleNamespace(name="Push", slots=[1, 2, 3]),
            )
            return DayFacts(food=food, workout=planned_workout)
        case ViewKind.WEIGHT_TREND:
            return SimpleNamespace(
                hidden=False,
                trend_words="Your trend is down about 0.4 kg a week.",
                trend_kg=Decimal("81.34"),
                rate=(Decimal("-0.42"), Decimal("-0.5")),
                points=[object()] * 9,
            )
        case ViewKind.WORKOUT:
            return SimpleNamespace(
                in_progress=SimpleNamespace(started_at=datetime(2026, 9, 28, 18, 0, tzinfo=UTC)),
                routine=SimpleNamespace(name="Push", slots=[1, 2, 3]),
            )
        case ViewKind.RECORDS:
            return [
                SimpleNamespace(
                    exercise=SimpleNamespace(name="Bench Press"),
                    heaviest=SimpleNamespace(weight_kg=Decimal("80")),
                    e1rm_kg=Decimal("93.33"),
                    sessions=4,
                )
            ]
        case _:
            return None


def _dump_params(params: ViewParams) -> dict[str, Any]:
    dumped = params.model_dump(mode="json", exclude_none=True)
    if not dumped.get("adjustments"):
        dumped.pop("adjustments", None)
    return dumped


def _snapshot_view(kind: ViewKind, spec: ViewSpec) -> dict[str, Any]:
    raw_samples = _SAMPLE_PARAMS.get(kind, ({},))
    params_samples: list[dict[str, Any]] = []
    first_validated: ViewParams | None = None
    for raw in raw_samples:
        validated = spec.validate(raw)
        if first_validated is None:
            first_validated = validated
        params_samples.append(
            {
                "input": dict(raw),
                "params": _dump_params(validated),
                "caption": spec.caption(validated),
                "key": spec.key(validated),
                "view_id": spec.view_id(validated),
            }
        )
    assert first_validated is not None
    sample_summary = spec.summary(_sample_result(kind))
    sample_event = ViewRef(
        kind=kind,
        view_id=spec.view_id(first_validated),
        params=_dump_params(first_validated),
        focus=True,
        caption=spec.caption(first_validated),
        summary=sample_summary,
    ).event()
    return {
        "name": spec.name.value,
        "description": spec.description,
        "path": spec.path,
        "status": spec.status.value,
        "version": spec.version,
        "tools": list(spec.tools),
        "supersedes": [k.value for k in spec.supersedes],
        "show": (
            None
            if spec.show is None
            else {
                "line": spec.show.line,
                "button": spec.show.button,
                "where": spec.show.where,
            }
        ),
        "params_schema": spec.params.model_json_schema(),
        "params_samples": params_samples,
        "summary": sample_summary,
        "sample_event": sample_event,
    }


def snapshot() -> dict[str, Any]:
    """Capture the serialisable contract of every live view and the ``present`` tool."""
    live_kinds = sorted((kind for kind in CATALOG if live(kind)), key=lambda k: k.value)
    present_spec = next(spec for spec in present_tools.SPECS if spec.name == "present")
    return {
        "live_views": [kind.value for kind in live_kinds],
        "present_rule": PRESENT_RULE,
        "non_surfacing": sorted(NON_SURFACING),
        "present_tool": {
            "name": present_spec.name,
            "description": present_spec.description,
            "args_schema": present_spec.args.model_json_schema(),
            "model_schema": present_spec.schema(),
        },
        "views": {kind.value: _snapshot_view(kind, CATALOG[kind]) for kind in live_kinds},
    }


def _serialise(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, sort_keys=True, default=str) + "\n"


def test_live_views_serialise_as_on_main() -> None:
    golden: Any = json.loads(FIXTURE.read_text(encoding="utf-8"))
    current: Any = json.loads(_serialise(snapshot()))
    assert current == golden, (
        "a live ADR 0005 view changed shape; ADR 0007 requires additive-only changes. "
        "If the change is deliberate, regenerate from main with: "
        "uv run python tests/unit/test_views_unchanged.py --write"
    )


if __name__ == "__main__":
    if "--write" in sys.argv[1:]:
        FIXTURE.parent.mkdir(parents=True, exist_ok=True)
        FIXTURE.write_text(_serialise(snapshot()), encoding="utf-8")
    else:
        sys.stdout.write(_serialise(snapshot()))
