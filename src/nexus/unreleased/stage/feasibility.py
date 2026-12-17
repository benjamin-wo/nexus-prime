"""Deterministic feasibility checks and mutations for Stage itinerary timelines.

Pure, side-effect-free code: no I/O of its own. External routing is injected through ``LegTime``
and always falls back to a haversine estimate so itinerary edits never fail or stall.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable, Sequence
from typing import Literal

from nexus.unreleased.stage.schemas import (
    Conflict,
    FeasibilityIssue,
    ItineraryDay,
    ItinerarySlot,
    ItineraryTimelinePayload,
)

TransitMode = Literal["walk", "transit", "drive"]
LegTime = Callable[[ItinerarySlot, ItinerarySlot, TransitMode], Awaitable[int | None]]

_EARTH_RADIUS_KM = 6371.0
_DETOUR_FACTOR = 1.3
_WALK_THRESHOLD_KM = 1.2
_TIGHT_GAP_MIN = 10
_REFLOW_STEP_MIN = 5
_SUGGEST_STEP_MIN = 15
_MAX_MINUTES = 23 * 60 + 59

_MODE_SPEED_AND_WAIT: dict[TransitMode, tuple[float, float]] = {
    "walk": (4.5, 0.0),
    "transit": (18.0, 8.0),
    "drive": (25.0, 4.0),
}


def _parse_hhmm(value: str) -> int:
    parts = value.strip().split(":")
    if len(parts) != 2:
        raise ValueError(f"Invalid HH:MM time: {value!r}")
    hours, minutes = int(parts[0]), int(parts[1])
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        raise ValueError(f"Out-of-range HH:MM time: {value!r}")
    return hours * 60 + minutes


def _format_hhmm(minutes: int) -> str:
    clamped = max(0, min(_MAX_MINUTES, minutes))
    return f"{clamped // 60:02d}:{clamped % 60:02d}"


def _ceil_to(minutes: int, step: int) -> int:
    if minutes <= 0:
        return 0
    return ((minutes + step - 1) // step) * step


def _parse_opening(opening: str) -> tuple[int, int] | None:
    if "-" not in opening:
        return None
    open_str, close_str = opening.split("-", 1)
    try:
        open_min = _parse_hhmm(open_str)
        close_clean = close_str.strip()
        close_min = 24 * 60 if close_clean == "24:00" else _parse_hhmm(close_clean)
    except ValueError:
        return None
    return open_min, close_min


def _slot_distance_km(a: ItinerarySlot, b: ItinerarySlot) -> float | None:
    if a.lat is None or a.lng is None or b.lat is None or b.lng is None:
        return None
    phi1 = math.radians(a.lat)
    phi2 = math.radians(b.lat)
    dphi = math.radians(b.lat - a.lat)
    dlambda = math.radians(b.lng - a.lng)
    h = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2.0 * _EARTH_RADIUS_KM * math.asin(math.sqrt(min(1.0, h)))


def _renumber_anchors(slots: Sequence[ItinerarySlot]) -> list[ItinerarySlot]:
    return [
        slot.model_copy(update={"anchor_ref": f"#{idx}"}) for idx, slot in enumerate(slots, start=1)
    ]


def haversine_minutes(a: ItinerarySlot, b: ItinerarySlot, mode: TransitMode) -> int | None:
    """Estimate travel time in whole minutes (min 1), or ``None`` if coordinates are missing."""
    dist_km = _slot_distance_km(a, b)
    if dist_km is None:
        return None
    speed_kmh, wait_min = _MODE_SPEED_AND_WAIT[mode]
    travel_min = (dist_km * _DETOUR_FACTOR / speed_kmh) * 60.0 + wait_min
    return max(1, math.ceil(travel_min))


def choose_mode(a: ItinerarySlot, b: ItinerarySlot) -> TransitMode:
    """Pick ``"walk"`` when straight-line distance is <= 1.2 km (or unknown), else ``"transit"``."""
    dist_km = _slot_distance_km(a, b)
    if dist_km is None or dist_km <= _WALK_THRESHOLD_KM:
        return "walk"
    return "transit"


def fallback_leg_time() -> LegTime:
    """Return a ``LegTime`` callable backed solely by ``haversine_minutes``."""

    async def _leg(a: ItinerarySlot, b: ItinerarySlot, mode: TransitMode) -> int | None:
        return haversine_minutes(a, b, mode)

    return _leg


async def leg_with_fallback(
    primary: LegTime | None,
    a: ItinerarySlot,
    b: ItinerarySlot,
    mode: TransitMode,
) -> int | None:
    """Try ``primary`` first; fall back to ``haversine_minutes`` on ``None`` or any exception."""
    if primary is not None:
        try:
            minutes = await primary(a, b, mode)
        except Exception:
            minutes = None
        if minutes is not None:
            return minutes
    return haversine_minutes(a, b, mode)


def reflow(day: ItineraryDay, legs: Sequence[int | None]) -> ItineraryDay:
    """Recompute non-fixed slot start times from ``legs`` and set ``transit_to_next_min``."""
    expected_legs = max(0, len(day.slots) - 1)
    if len(legs) != expected_legs:
        raise ValueError(f"Expected {expected_legs} leg durations, got {len(legs)}")
    if not day.slots:
        return day.model_copy(update={"slots": []})

    updated: list[ItinerarySlot] = []
    prev_end_min = 0

    for idx, slot in enumerate(day.slots):
        if idx == 0 or slot.fixed_start:
            start_min = _parse_hhmm(slot.start)
            start_str = slot.start
        else:
            leg_min = legs[idx - 1] or 0
            start_min = min(_MAX_MINUTES, _ceil_to(prev_end_min + leg_min, _REFLOW_STEP_MIN))
            start_str = _format_hhmm(start_min)

        transit_to_next = legs[idx] if idx < len(day.slots) - 1 else None
        updated.append(
            slot.model_copy(update={"start": start_str, "transit_to_next_min": transit_to_next})
        )
        prev_end_min = start_min + slot.duration_min

    return day.model_copy(update={"slots": updated})


def find_issues(day: ItineraryDay) -> list[FeasibilityIssue]:
    """Find transit-gap, overlap, and opening-hours issues across a day's slots."""
    issues: list[FeasibilityIssue] = []

    for idx, slot in enumerate(day.slots):
        if idx > 0 and slot.fixed_start:
            prev = day.slots[idx - 1]
            prev_end = _parse_hhmm(prev.start) + prev.duration_min
            leg = prev.transit_to_next_min or 0
            arrival = prev_end + leg
            slot_start = _parse_hhmm(slot.start)
            gap = slot_start - arrival

            if gap < 0 or (leg > 0 and gap < _TIGHT_GAP_MIN):
                kind: Conflict = "transit_gap" if leg > 0 else "overlap"
                if gap < 0:
                    late = -gap
                    if leg > 0:
                        message = (
                            f"{leg} min transit; arrives {late} min late"
                            f" for {slot.start} {slot.title}"
                        )
                    else:
                        message = f"Arrives {late} min late for {slot.start} {slot.title} (overlap)"
                else:
                    message = f"{leg} min transit; only {gap} min before {slot.start} {slot.title}"
                suggested_min = min(
                    _MAX_MINUTES,
                    _ceil_to(arrival + _TIGHT_GAP_MIN, _SUGGEST_STEP_MIN),
                )
                issues.append(
                    FeasibilityIssue(
                        day_key=day.key,
                        slot_id=slot.slot_id,
                        kind=kind,
                        message=message,
                        suggested_start=_format_hhmm(suggested_min),
                    )
                )

        if slot.opening is not None:
            parsed = _parse_opening(slot.opening)
            if parsed is not None:
                open_min, close_min = parsed
                start_min = _parse_hhmm(slot.start)
                end_min = start_min + slot.duration_min
                if not (open_min <= start_min and end_min <= close_min):
                    suggested = (
                        _format_hhmm(open_min)
                        if open_min + slot.duration_min <= close_min
                        else None
                    )
                    issues.append(
                        FeasibilityIssue(
                            day_key=day.key,
                            slot_id=slot.slot_id,
                            kind="closed",
                            message=f"{slot.title} is open {slot.opening}",
                            suggested_start=suggested,
                        )
                    )

    return issues


async def check_day(
    day: ItineraryDay,
    leg_time: LegTime | None = None,
) -> tuple[ItineraryDay, list[FeasibilityIssue]]:
    """Resolve transit modes and legs concurrently, reflow the day, and collect issues."""
    if not day.slots:
        return day.model_copy(update={"slots": []}), []

    pairs = list(zip(day.slots, day.slots[1:], strict=False))
    modes: list[TransitMode] = [choose_mode(a, b) for a, b in pairs]
    legs = list(
        await asyncio.gather(
            *(
                leg_with_fallback(leg_time, a, b, mode)
                for (a, b), mode in zip(pairs, modes, strict=True)
            )
        )
    )

    slots_with_modes = [
        slot.model_copy(update={"transit_mode": modes[idx] if idx < len(modes) else None})
        for idx, slot in enumerate(day.slots)
    ]
    reflowed = reflow(day.model_copy(update={"slots": slots_with_modes}), legs)
    return reflowed, find_issues(reflowed)


async def check_trip(
    payload: ItineraryTimelinePayload,
    leg_time: LegTime | None = None,
) -> ItineraryTimelinePayload:
    """Run ``check_day`` across every day in the trip and replace ``days`` and ``issues``."""
    results = await asyncio.gather(*(check_day(day, leg_time) for day in payload.days))
    new_days = [day for day, _ in results]
    all_issues = [issue for _, day_issues in results for issue in day_issues]
    return payload.model_copy(update={"days": new_days, "issues": all_issues})


def move_slot(day: ItineraryDay, slot_id: str, new_index: int) -> ItineraryDay:
    """Reorder ``slot_id`` to ``new_index`` (clamped) and renumber anchors ``#1``..``#n``."""
    match_index = next(
        (idx for idx, slot in enumerate(day.slots) if slot.slot_id == slot_id),
        None,
    )
    if match_index is None:
        raise KeyError(slot_id)

    remaining = list(day.slots)
    moved = remaining.pop(match_index)
    clamped = max(0, min(new_index, len(remaining)))
    remaining.insert(clamped, moved)
    return day.model_copy(update={"slots": _renumber_anchors(remaining)})


def apply_fix(day: ItineraryDay, slot_id: str, new_start: str) -> ItineraryDay:
    """Set ``slot_id``'s start time to ``new_start`` and pin it (``fixed_start``), so the
    next reflow keeps the time the user chose instead of recomputing it."""
    normalized = _format_hhmm(_parse_hhmm(new_start))
    found = False
    updated: list[ItinerarySlot] = []
    for slot in day.slots:
        if slot.slot_id == slot_id:
            found = True
            updated.append(slot.model_copy(update={"start": normalized, "fixed_start": True}))
        else:
            updated.append(slot)
    if not found:
        raise KeyError(slot_id)
    return day.model_copy(update={"slots": updated})


def add_slot(
    day: ItineraryDay,
    slot: ItinerarySlot,
    after_start: str | None = None,
) -> ItineraryDay:
    """Insert ``slot`` in chronological order (by ``after_start`` or ``slot.start``)."""
    key_min = _parse_hhmm(after_start if after_start is not None else slot.start)
    insert_at = len(day.slots)
    for idx, existing in enumerate(day.slots):
        if _parse_hhmm(existing.start) > key_min:
            insert_at = idx
            break

    updated = list(day.slots)
    updated.insert(insert_at, slot)
    return day.model_copy(update={"slots": _renumber_anchors(updated)})


def retime_slot(day: ItineraryDay, slot_id: str, new_start: str) -> ItineraryDay:
    """Give ``slot_id`` the time the user named: pinned there (reflow keeps it) and put where
    that time falls among the other stops as they show now."""
    pinned = apply_fix(day, slot_id, new_start)
    slot = next(s for s in pinned.slots if s.slot_id == slot_id)
    others = [s for s in pinned.slots if s.slot_id != slot_id]
    return add_slot(pinned.model_copy(update={"slots": others}), slot)
