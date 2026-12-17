"""View catalog capabilities and Stage registration (ADR 0007, decision 1)."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from nexus.agent import view_data
from nexus.agent.stage_views import kind_for_template
from nexus.agent.tools import present as present_tool
from nexus.agent.view_capabilities import (
    Capabilities,
    Surface,
    card_views,
    on_surface,
    stage_views,
)
from nexus.agent.views import (
    CATALOG,
    NoParams,
    ViewKind,
    ViewSpec,
    ViewStatus,
    live,
    surfaced,
)
from nexus.domain.errors import InvalidInput
from nexus.domain.ledger import UserId
from nexus.unreleased.stage import builders, feasibility
from nexus.unreleased.stage.ops import new_screen
from nexus.unreleased.stage.repository import InMemoryStageStore
from nexus.unreleased.stage.schemas import (
    PAYLOADS,
    DeepDiveReaderPayload,
    ItineraryDay,
    ItinerarySlot,
    ItineraryTimelinePayload,
    SideBySideComparisonPayload,
    VisualMoodboardPayload,
    validate_payload,
)

USER_ID = UserId(UUID("00000000-0000-0000-0000-000000000077"))

STAGE_KINDS = {
    ViewKind.AREAS: ("visual_moodboard", VisualMoodboardPayload),
    ViewKind.COMPARE_AREAS: ("side_by_side_comparison", SideBySideComparisonPayload),
    ViewKind.AREA_NOTES: ("deep_dive_reader", DeepDiveReaderPayload),
    ViewKind.ITINERARY: ("itinerary_timeline", ItineraryTimelinePayload),
}

LIVE_ADR0005_KINDS = {
    ViewKind.MONTH_OUTLOOK,
    ViewKind.ENTRY,
    ViewKind.BUDGETS,
    ViewKind.SPENDING,
    ViewKind.TRIP_BUDGET,
    ViewKind.TRIP_PLAN,
    ViewKind.TRIPS,
    ViewKind.PORTFOLIO,
    ViewKind.TODAY,
    ViewKind.WEIGHT_TREND,
    ViewKind.WORKOUT,
    ViewKind.RECORDS,
}


def test_default_capabilities_are_card_only_with_no_anchors_edits_or_checks() -> None:
    caps = Capabilities()
    assert caps.surfaces == frozenset({Surface.CARD})
    assert caps.anchors is None
    assert caps.editable == ()
    assert caps.checks == ()
    assert caps.payload is None
    assert caps.template is None

    spec = ViewSpec(
        ViewKind.TRIPS,
        "Example",
        NoParams,
        "/travel",
        lambda _: "Example",
        lambda _: None,
        ViewStatus.LIVE,
    )
    assert spec.capabilities == Capabilities()
    assert on_surface(spec, Surface.CARD) is True
    assert on_surface(spec, Surface.STAGE) is False


def test_every_live_adr_0005_view_has_default_capabilities() -> None:
    live_kinds = {k for k in CATALOG if live(k)}
    assert live_kinds == LIVE_ADR0005_KINDS
    for kind in live_kinds:
        spec = CATALOG[kind]
        assert spec.capabilities == Capabilities(), kind
        assert on_surface(spec, Surface.CARD)
        assert not on_surface(spec, Surface.STAGE)
    assert set(card_views()) == LIVE_ADR0005_KINDS | {
        ViewKind.TRANSACTIONS,
        ViewKind.AFFORDABILITY,
    }


def test_stage_views_are_stage_only_and_absent_from_present() -> None:
    found = stage_views()
    assert set(found) == set(STAGE_KINDS)
    assert set(card_views()).isdisjoint(set(found))

    present_spec = present_tool.SPECS[0]
    for kind, (template, payload_cls) in STAGE_KINDS.items():
        spec = found[kind]
        assert spec.status is ViewStatus.STAGE
        assert not live(kind)
        assert spec.capabilities.surfaces == frozenset({Surface.STAGE})
        assert on_surface(spec, Surface.STAGE)
        assert not on_surface(spec, Surface.CARD)
        assert spec.capabilities.template == template
        assert spec.capabilities.payload is payload_cls
        assert spec.capabilities.anchors is not None
        assert kind.value not in present_spec.description
        assert surfaced("present", {"view": kind.value}) is None
        assert surfaced("show", {"view": kind.value}) is None

        # Passing a Stage-only view to present/check yields the same error shape as an unknown view.
        with pytest.raises(InvalidInput) as unknown_err:
            view_data.check("does.not.exist", {})
        with pytest.raises(InvalidInput) as stage_err:
            view_data.check(kind.value, {})
        expected_tail = str(unknown_err.value).split("; ", 1)[1]
        assert str(stage_err.value) == f"no view called {kind.value!r}; {expected_tail}"
        assert kind.value not in expected_tail

    itinerary = found[ViewKind.ITINERARY]
    assert itinerary.capabilities.editable == ("move", "add", "remove", "apply_fix")
    assert len(itinerary.capabilities.checks) == 1
    for other in (ViewKind.AREAS, ViewKind.COMPARE_AREAS, ViewKind.AREA_NOTES):
        assert found[other].capabilities.editable == ()
        assert found[other].capabilities.checks == ()


def test_payloads_and_validate_payload_read_the_catalog() -> None:
    assert dict(PAYLOADS) == {
        "visual_moodboard": VisualMoodboardPayload,
        "side_by_side_comparison": SideBySideComparisonPayload,
        "deep_dive_reader": DeepDiveReaderPayload,
        "itinerary_timeline": ItineraryTimelinePayload,
    }

    valid = validate_payload(
        "visual_moodboard",
        {
            "layout": "2x2",
            "items": [{"anchor_ref": "#1", "title": "Okazaki", "subtitle": "Calm"}],
        },
    )
    assert valid["items"][0]["title"] == "Okazaki"

    with pytest.raises(ValidationError):
        validate_payload("visual_moodboard", {"items": [{"nope": 1}]})
    with pytest.raises(ValidationError):
        validate_payload("side_by_side_comparison", {"columns": "bad"})
    with pytest.raises(ValidationError):
        validate_payload("deep_dive_reader", {"subtitle": "only subtitle"})
    with pytest.raises(ValidationError):
        validate_payload("itinerary_timeline", {"city": "Kyoto"})


async def test_anchors_functions_match_builders_and_screens_carry_catalog_kind() -> None:
    src = builders.Sources(user_id=USER_ID)
    moodboard = await builders.areas_moodboard(src, "Kyoto", ["quiet mornings"])
    comparison = await builders.compare_areas(src, [("#1", "higashiyama"), ("#2", "okazaki")])
    reader = await builders.area_reader(src, "okazaki", "what's walkable before 8 am?")
    plan = await builders.trip_plan(src, "okazaki", 2, None, True)

    cases = [
        (ViewKind.AREAS, moodboard, ["#1", "#2", "#3", "#4"]),
        (ViewKind.COMPARE_AREAS, comparison, ["#1", "#2"]),
        (ViewKind.AREA_NOTES, reader, ["#1", "#2", "#3", "#4"]),
        (ViewKind.ITINERARY, plan, ["#1", "#2", "#3", "#4", "#5", "#6"]),
    ]

    store = InMemoryStageStore()
    for kind, built, expected_refs in cases:
        spec = CATALOG[kind]
        assert spec.capabilities.anchors is not None
        computed = spec.capabilities.anchors(built.payload)
        assert [a.ref for a in computed] == expected_refs
        assert [(a.ref, a.entity_type, a.entity_id, a.label) for a in computed] == [
            (a.ref, a.entity_type, a.entity_id, a.label) for a in built.anchors
        ]
        assert built.kind == kind.value
        assert kind_for_template(built.template) == kind.value

        screen = new_screen(
            built.template,
            built.title,
            built.glasses_chip,
            built.crumb,
            built.anchors,
            built.payload,
            kind=built.kind,
        )
        assert screen.kind == kind.value
        await store.save(USER_ID, screen)

    recent = await store.recent(USER_ID)
    assert {s.kind for s in recent} == {k.value for k in STAGE_KINDS}


async def test_itinerary_check_capability_runs_feasibility() -> None:
    spec = CATALOG[ViewKind.ITINERARY]
    [check] = spec.capabilities.checks

    src = builders.Sources(user_id=USER_ID)
    built = await builders.trip_plan(src, "okazaki", 1, None, True)
    checked = await feasibility.check_trip(
        ItineraryTimelinePayload.model_validate(built.payload), None
    )
    assert check(checked) == []

    conflict_payload = ItineraryTimelinePayload(
        city="Kyoto",
        active_day="day_1",
        days=[
            ItineraryDay(
                key="day_1",
                label="Day 1",
                slots=[
                    ItinerarySlot(
                        slot_id="s1",
                        anchor_ref="#1",
                        start="10:15",
                        duration_min=60,
                        title="Temple",
                        kind="sight",
                        transit_to_next_min=38,
                    ),
                    ItinerarySlot(
                        slot_id="s2",
                        anchor_ref="#2",
                        start="12:00",
                        duration_min=60,
                        title="Lunch",
                        kind="meal",
                        fixed_start=True,
                    ),
                ],
            )
        ],
    )
    issues = check(conflict_payload.model_dump(mode="json"))
    assert len(issues) == 1
    assert issues[0].kind == "transit_gap"
    assert issues[0].suggested_start == "12:15"


def test_only_the_itinerary_is_editable_and_money_and_health_stay_read_only() -> None:
    """ADR 0007 decision 3: edits are for plans. No finance, investment or health view can
    declare an edit, anchors (and so a way to point at a figure to change it), a check, or
    a place on the Stage."""
    editable = {kind for kind, spec in CATALOG.items() if spec.capabilities.editable}
    assert editable == {ViewKind.ITINERARY}

    read_only = ("finance.", "invest.", "health.")
    guarded = [kind for kind in CATALOG if kind.value.startswith(read_only)]
    assert set(guarded) >= {
        ViewKind.MONTH_OUTLOOK,
        ViewKind.TRANSACTIONS,
        ViewKind.AFFORDABILITY,
        ViewKind.PORTFOLIO,
        ViewKind.TODAY,
        ViewKind.RECORDS,
    }
    for kind in guarded:
        caps = CATALOG[kind].capabilities
        assert caps.editable == (), kind
        assert caps.anchors is None, kind
        assert caps.checks == (), kind
        assert caps.surfaces == frozenset({Surface.CARD}), kind
        assert caps.payload is None and caps.template is None, kind
        assert not on_surface(CATALOG[kind], Surface.STAGE), kind
    # Whatever may be edited or anchored is a Stage view of travel, nothing else.
    assert all(
        kind.value.startswith("travel.")
        for kind, spec in CATALOG.items()
        if spec.capabilities.editable or spec.capabilities.anchors
    )
