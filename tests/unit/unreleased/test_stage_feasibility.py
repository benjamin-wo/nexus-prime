"""Unit tests for deterministic Stage itinerary feasibility checks and mutations."""

from __future__ import annotations

import pytest

from nexus.unreleased.stage.feasibility import (
    TransitMode,
    add_slot,
    apply_fix,
    check_day,
    check_trip,
    choose_mode,
    fallback_leg_time,
    find_issues,
    haversine_minutes,
    leg_with_fallback,
    move_slot,
    reflow,
)
from nexus.unreleased.stage.schemas import (
    ItineraryDay,
    ItinerarySlot,
    ItineraryTimelinePayload,
    SlotKind,
)


def _slot(
    slot_id: str,
    title: str,
    start: str = "09:00",
    duration_min: int = 60,
    *,
    anchor_ref: str = "#1",
    kind: SlotKind = "sight",
    lat: float | None = None,
    lng: float | None = None,
    opening: str | None = None,
    fixed_start: bool = False,
    transit_to_next_min: int | None = None,
) -> ItinerarySlot:
    return ItinerarySlot(
        slot_id=slot_id,
        anchor_ref=anchor_ref,
        start=start,
        duration_min=duration_min,
        title=title,
        kind=kind,
        lat=lat,
        lng=lng,
        opening=opening,
        fixed_start=fixed_start,
        transit_to_next_min=transit_to_next_min,
    )


def test_haversine_known_kyoto_pair_and_modes() -> None:
    nanzenji = _slot("nanzenji", "Nanzen-ji", lat=35.0110, lng=135.7930)
    kiyomizu = _slot("kiyomizu", "Kiyomizu-dera", lat=34.9949, lng=135.7850)
    nearby = _slot("heian", "Heian Shrine", lat=35.0159, lng=135.7824)
    no_coords = _slot("lunch", "Lunch")

    # Straight-line distance Nanzen-ji -> Kiyomizu-dera is ~1.933 km (> 1.2 km -> transit).
    # With 1.3 detour factor (~2.513 km):
    #   walk @ 4.5 km/h          -> ~33.5 min -> ceil = 34
    #   transit @ 18 km/h + 8 m  -> ~16.4 min -> ceil = 17
    #   drive @ 25 km/h + 4 m    -> ~10.0 min -> ceil = 11
    assert haversine_minutes(nanzenji, kiyomizu, "walk") == 34
    assert haversine_minutes(nanzenji, kiyomizu, "transit") == 17
    assert haversine_minutes(nanzenji, kiyomizu, "drive") == 11
    assert choose_mode(nanzenji, kiyomizu) == "transit"

    # Nearby pair (~1.11 km <= 1.2 km) -> walk.
    assert choose_mode(nanzenji, nearby) == "walk"

    # Identical coordinates clamp to min 1 minute for walk.
    assert haversine_minutes(nanzenji, nanzenji, "walk") == 1
    assert haversine_minutes(nanzenji, nanzenji, "transit") == 8
    assert haversine_minutes(nanzenji, nanzenji, "drive") == 4

    # Missing coordinates yield None for haversine and default to "walk".
    assert haversine_minutes(nanzenji, no_coords, "walk") is None
    assert haversine_minutes(no_coords, kiyomizu, "transit") is None
    assert choose_mode(nanzenji, no_coords) == "walk"


async def test_fallback_leg_time_and_leg_with_fallback() -> None:
    nanzenji = _slot("nanzenji", "Nanzen-ji", lat=35.0110, lng=135.7930)
    kiyomizu = _slot("kiyomizu", "Kiyomizu-dera", lat=34.9949, lng=135.7850)

    fallback = fallback_leg_time()
    assert await fallback(nanzenji, kiyomizu, "transit") == 17

    async def returns_none(a: ItinerarySlot, b: ItinerarySlot, mode: TransitMode) -> int | None:
        return None

    async def raises(a: ItinerarySlot, b: ItinerarySlot, mode: TransitMode) -> int | None:
        raise RuntimeError("routing service down")

    async def returns_fixed(a: ItinerarySlot, b: ItinerarySlot, mode: TransitMode) -> int | None:
        return 38

    assert await leg_with_fallback(None, nanzenji, kiyomizu, "walk") == 34
    assert await leg_with_fallback(returns_none, nanzenji, kiyomizu, "transit") == 17
    assert await leg_with_fallback(raises, nanzenji, kiyomizu, "transit") == 17
    assert await leg_with_fallback(returns_fixed, nanzenji, kiyomizu, "transit") == 38


def test_reflow_preserves_fixed_lunch_and_rounds_up_to_five_minutes() -> None:
    day = ItineraryDay(
        key="day_1",
        label="Day 1 · Okazaki",
        slots=[
            _slot("coffee", "Morning Coffee", start="08:00", duration_min=40, anchor_ref="#1"),
            _slot("shrine", "Nanzen-ji", start="10:00", duration_min=75, anchor_ref="#2"),
            _slot(
                "lunch",
                "Lunch",
                start="12:00",
                duration_min=60,
                anchor_ref="#3",
                kind="meal",
                fixed_start=True,
            ),
            _slot("museum", "Kyoto Museum", start="15:00", duration_min=90, anchor_ref="#4"),
        ],
    )

    # Legs: 12 min (08:40 + 12 = 08:52 -> 08:55), 18 min (fixed lunch stays 12:00),
    # None (0 min -> 13:00).
    reflowed = reflow(day, [12, 18, None])

    assert [s.start for s in reflowed.slots] == ["08:00", "08:55", "12:00", "13:00"]
    assert [s.transit_to_next_min for s in reflowed.slots] == [12, 18, None, None]
    # Original day is not mutated.
    assert [s.start for s in day.slots] == ["08:00", "10:00", "12:00", "15:00"]


def test_reflow_clamps_at_end_of_day() -> None:
    day = ItineraryDay(
        key="day_1",
        label="Late Night",
        slots=[
            _slot("s1", "Dinner", start="23:10", duration_min=45, anchor_ref="#1"),
            _slot("s2", "Bar", start="23:30", duration_min=30, anchor_ref="#2"),
        ],
    )
    reflowed = reflow(day, [20])
    assert reflowed.slots[1].start == "23:59"


async def test_storyboard_kiyomizu_before_fixed_lunch_suggests_1245() -> None:
    day = ItineraryDay(
        key="day_1",
        label="Day 1 · Okazaki & Higashiyama",
        slots=[
            _slot(
                "nanzenji",
                "Nanzen-ji",
                start="09:00",
                duration_min=90,
                anchor_ref="#1",
                lat=35.0110,
                lng=135.7930,
            ),
            _slot(
                "lunch",
                "Lunch",
                start="12:00",
                duration_min=60,
                anchor_ref="#2",
                kind="meal",
                lat=35.0140,
                lng=135.7830,
                fixed_start=True,
            ),
            _slot(
                "kiyomizu",
                "Kiyomizu-dera",
                start="13:30",
                duration_min=60,
                anchor_ref="#3",
                lat=34.9949,
                lng=135.7850,
            ),
        ],
    )

    # User moves Kiyomizu-dera before fixed 12:00 Lunch.
    reordered = move_slot(day, "kiyomizu", 1)
    assert [s.slot_id for s in reordered.slots] == ["nanzenji", "kiyomizu", "lunch"]
    assert [s.anchor_ref for s in reordered.slots] == ["#1", "#2", "#3"]

    async def fixed_legs(a: ItinerarySlot, b: ItinerarySlot, mode: TransitMode) -> int | None:
        if (a.slot_id, b.slot_id) == ("nanzenji", "kiyomizu"):
            return 15
        if (a.slot_id, b.slot_id) == ("kiyomizu", "lunch"):
            return 38
        return 10

    # Nanzen-ji 09:00-10:30 + 15 min -> Kiyomizu-dera 10:45-11:45.
    # Kiyomizu-dera ends 11:45 + 38 min transit = arrives 12:23 (23 min late for 12:00 Lunch).
    # Earliest feasible lunch = 12:23 + 10 min buffer = 12:33 -> ceil to 15 min = 12:45.
    checked, issues = await check_day(reordered, fixed_legs)

    assert checked.slots[1].start == "10:45"
    assert checked.slots[1].transit_to_next_min == 38
    assert len(issues) == 1
    issue = issues[0]
    assert issue.day_key == "day_1"
    assert issue.slot_id == "lunch"
    assert issue.kind == "transit_gap"
    assert "38 min" in issue.message
    assert "23 min late" in issue.message
    assert issue.suggested_start == "12:45"

    # Applying the suggested fix resolves the conflict.
    fixed_day = apply_fix(checked, "lunch", issue.suggested_start)
    assert fixed_day.slots[2].fixed_start is True
    _, post_issues = await check_day(fixed_day, fixed_legs)
    assert post_issues == []


def test_find_issues_tight_gap_and_zero_transit_overlap() -> None:
    tight_day = ItineraryDay(
        key="day_1",
        label="Tight Gap",
        slots=[
            _slot("a", "Shrine", start="10:15", duration_min=60, transit_to_next_min=38),
            _slot("b", "Lunch", start="12:00", duration_min=60, kind="meal", fixed_start=True),
        ],
    )
    # 10:15 + 60 = 11:15; + 38 = 11:53 -> gap = 7 min (< 10 min tight threshold).
    # Suggested: 11:53 + 10 = 12:03 -> ceil 15 = 12:15.
    tight_issues = find_issues(tight_day)
    assert len(tight_issues) == 1
    assert tight_issues[0].kind == "transit_gap"
    assert tight_issues[0].message == "38 min transit; only 7 min before 12:00 Lunch"
    assert tight_issues[0].suggested_start == "12:15"

    overlap_day = ItineraryDay(
        key="day_1",
        label="Direct Overlap",
        slots=[
            _slot("a", "Workshop", start="11:00", duration_min=75, transit_to_next_min=None),
            _slot("b", "Lunch", start="12:00", duration_min=60, kind="meal", fixed_start=True),
        ],
    )
    overlap_issues = find_issues(overlap_day)
    assert len(overlap_issues) == 1
    assert overlap_issues[0].kind == "overlap"
    assert overlap_issues[0].suggested_start == "12:30"


def test_find_issues_closed_hours() -> None:
    day = ItineraryDay(
        key="day_2",
        label="Day 2",
        slots=[
            _slot(
                "too_early",
                "Moss Temple",
                start="07:30",
                duration_min=60,
                opening="08:30-17:00",
            ),
            _slot(
                "too_late",
                "Silver Pavilion",
                start="16:30",
                duration_min=60,
                opening="08:30-17:00",
            ),
            _slot(
                "never_fits",
                "Tiny Gallery",
                start="11:00",
                duration_min=90,
                opening="11:00-12:00",
            ),
            _slot(
                "just_right",
                "Tea House",
                start="14:00",
                duration_min=60,
                opening="10:00-18:00",
            ),
        ],
    )

    issues = find_issues(day)
    assert [(i.slot_id, i.kind, i.suggested_start) for i in issues] == [
        ("too_early", "closed", "08:30"),
        ("too_late", "closed", "08:30"),
        ("never_fits", "closed", None),
    ]
    assert issues[0].day_key == "day_2"
    assert issues[0].message == "Moss Temple is open 08:30-17:00"
    assert issues[2].message == "Tiny Gallery is open 11:00-12:00"


def test_move_slot_renumbers_clamps_and_raises_on_unknown() -> None:
    day = ItineraryDay(
        key="day_1",
        label="Day 1",
        slots=[
            _slot("s1", "First", start="09:00", anchor_ref="#1"),
            _slot("s2", "Second", start="10:30", anchor_ref="#2"),
            _slot("s3", "Third", start="12:00", anchor_ref="#3"),
        ],
    )

    moved_front = move_slot(day, "s3", -10)
    assert [s.slot_id for s in moved_front.slots] == ["s3", "s1", "s2"]
    assert [s.anchor_ref for s in moved_front.slots] == ["#1", "#2", "#3"]
    # Times are untouched by move_slot.
    assert [s.start for s in moved_front.slots] == ["12:00", "09:00", "10:30"]

    moved_end = move_slot(day, "s1", 99)
    assert [s.slot_id for s in moved_end.slots] == ["s2", "s3", "s1"]
    assert [s.anchor_ref for s in moved_end.slots] == ["#1", "#2", "#3"]

    with pytest.raises(KeyError):
        move_slot(day, "missing", 0)


def test_add_slot_orders_chronologically_and_renumbers() -> None:
    day = ItineraryDay(
        key="day_1",
        label="Day 1",
        slots=[
            _slot("s1", "Morning", start="09:00", anchor_ref="#1"),
            _slot("s2", "Lunch", start="12:00", anchor_ref="#2", fixed_start=True),
            _slot("s3", "Dinner", start="18:00", anchor_ref="#3", fixed_start=True),
        ],
    )
    reset = _slot(
        "reset",
        "Hotel Reset",
        start="15:00",
        duration_min=90,
        kind="reset",
        fixed_start=True,
    )

    with_reset = add_slot(day, reset)
    assert [s.slot_id for s in with_reset.slots] == ["s1", "s2", "reset", "s3"]
    assert [s.anchor_ref for s in with_reset.slots] == ["#1", "#2", "#3", "#4"]

    # Explicit after_start places the slot right after the matching start time.
    coffee = _slot("coffee", "Afternoon Coffee", start="13:30", duration_min=30, kind="cafe")
    with_coffee = add_slot(with_reset, coffee, after_start="12:00")
    assert [s.slot_id for s in with_coffee.slots] == ["s1", "s2", "coffee", "reset", "s3"]
    assert [s.anchor_ref for s in with_coffee.slots] == ["#1", "#2", "#3", "#4", "#5"]


async def test_check_day_falls_back_on_error_and_uses_fixed_leg_time() -> None:
    day = ItineraryDay(
        key="day_1",
        label="Day 1",
        slots=[
            _slot(
                "nanzenji",
                "Nanzen-ji",
                start="09:00",
                duration_min=60,
                anchor_ref="#1",
                lat=35.0110,
                lng=135.7930,
            ),
            _slot(
                "kiyomizu",
                "Kiyomizu-dera",
                start="10:00",
                duration_min=60,
                anchor_ref="#2",
                lat=34.9949,
                lng=135.7850,
            ),
        ],
    )

    async def failing_leg(a: ItinerarySlot, b: ItinerarySlot, mode: TransitMode) -> int | None:
        raise TimeoutError("maps timeout")

    checked_fallback, issues_fallback = await check_day(day, failing_leg)
    assert issues_fallback == []
    assert checked_fallback.slots[0].transit_mode == "transit"
    assert checked_fallback.slots[0].transit_to_next_min == 17
    assert checked_fallback.slots[1].transit_mode is None
    assert checked_fallback.slots[1].transit_to_next_min is None
    # 09:00 + 60 + 17 = 10:17 -> rounded UP to next 5 min = 10:20.
    assert checked_fallback.slots[1].start == "10:20"

    async def fixed_leg(a: ItinerarySlot, b: ItinerarySlot, mode: TransitMode) -> int | None:
        return 26

    checked_fixed, issues_fixed = await check_day(day, fixed_leg)
    assert issues_fixed == []
    assert checked_fixed.slots[0].transit_to_next_min == 26
    # 09:00 + 60 + 26 = 10:26 -> rounded UP to next 5 min = 10:30.
    assert checked_fixed.slots[1].start == "10:30"


async def test_check_trip_updates_all_days_and_collects_issues() -> None:
    payload = ItineraryTimelinePayload(
        city="Kyoto",
        active_day="day_1",
        days=[
            ItineraryDay(
                key="day_1",
                label="Day 1",
                slots=[
                    _slot("d1_a", "Shrine", start="08:00", duration_min=60, opening="09:00-17:00")
                ],
            ),
            ItineraryDay(
                key="day_2",
                label="Day 2",
                slots=[
                    _slot(
                        "d2_a",
                        "Nanzen-ji",
                        start="09:00",
                        duration_min=60,
                        lat=35.0110,
                        lng=135.7930,
                    ),
                    _slot(
                        "d2_b",
                        "Kiyomizu-dera",
                        start="10:00",
                        duration_min=60,
                        lat=34.9949,
                        lng=135.7850,
                    ),
                ],
            ),
        ],
    )

    checked = await check_trip(payload, None)
    assert checked.days[1].slots[1].start == "10:20"
    assert len(checked.issues) == 1
    assert checked.issues[0].day_key == "day_1"
    assert checked.issues[0].slot_id == "d1_a"
    assert checked.issues[0].kind == "closed"
