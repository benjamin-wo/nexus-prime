"""Stage actions shared by the controller (taps, drags) and the brain (voice fast paths).

Each helper changes the Stage only through ``StageOps``, so a spoken "undo" and the Undo chip
behave identically.
"""

from typing import Any

from nexus.agent.stage_views import anchors_for_template
from nexus.unreleased.stage.builders import find_area
from nexus.unreleased.stage.fixtures import AREAS_BY_ID
from nexus.unreleased.stage.ops import StageOps
from nexus.unreleased.stage.schemas import (
    DeepDiveReaderPayload,
    ItineraryDay,
    ItineraryTimelinePayload,
    StageScreen,
    VoiceAnchor,
)


def slot_positions(days: list[ItineraryDay]) -> dict[str, tuple[int, str, str]]:
    """slot_id -> (index in its day, start, anchor_ref)."""
    return {
        slot.slot_id: (i, slot.start, slot.anchor_ref)
        for day in days
        for i, slot in enumerate(day.slots)
    }


def changed_refs(before: list[ItineraryDay], after: list[ItineraryDay]) -> list[str]:
    """Anchor refs (in ``after``) of slots whose index or start differ from ``before``."""
    old = slot_positions(before)
    refs: list[str] = []
    for slot_id, (index, start, ref) in slot_positions(after).items():
        previous = old.get(slot_id)
        if previous is None or previous[0] != index or previous[1] != start:
            refs.append(ref)
    return refs


def undone_refs(restored: list[ItineraryDay], current: list[ItineraryDay]) -> list[str]:
    """Anchor refs (in ``restored``) of slots that differ from what is on screen now."""
    now = slot_positions(current)
    refs: list[str] = []
    for slot_id, (index, start, ref) in slot_positions(restored).items():
        seen = now.get(slot_id)
        if seen is None or seen[0] != index or seen[1] != start:
            refs.append(ref)
    return refs


def sync_slot_anchors(anchors: list[VoiceAnchor], days: list[ItineraryDay]) -> list[VoiceAnchor]:
    """Keep slot anchors pointing at their slot after a reorder renumbers the refs."""
    slots = {slot.slot_id: slot for day in days for slot in day.slots}
    synced: list[VoiceAnchor] = []
    for anchor in anchors:
        slot = slots.get(anchor.entity_id) if anchor.entity_type == "slot" else None
        if slot is None:
            synced.append(anchor)
        else:
            synced.append(anchor.model_copy(update={"ref": slot.anchor_ref, "label": slot.title}))
    return synced


def open_day_anchors(anchors: list[VoiceAnchor], payload: dict[str, Any]) -> list[VoiceAnchor]:
    """``anchors`` with the stops of the payload's open day: what "#2", "lunch" or a stop's
    name point at."""
    slots = [
        VoiceAnchor(ref=a.ref, entity_type="slot", entity_id=a.entity_id, label=a.label)
        for a in anchors_for_template("itinerary_timeline", payload)
    ]
    return [a for a in anchors if a.entity_type != "slot"] + slots


async def undo_screen(ops: StageOps, screen: StageScreen) -> bool:
    """Restore the screen's previous version. False (and a pill) when there is nothing to undo."""
    previous = ops.undo.pop(screen.screen_id)
    if previous is None:
        await ops.status("idle", "Nothing to undo")
        return False
    # Pinning and the open tab are not edits: keep them as they are now.
    restored = previous.model_copy(update={"pinned": screen.pinned})
    refs: list[str] = []
    if previous.template == "itinerary_timeline" and screen.template == "itinerary_timeline":
        before = ItineraryTimelinePayload.model_validate(previous.payload)
        now = ItineraryTimelinePayload.model_validate(screen.payload)
        refs = undone_refs(before.days, now.days)
        active_day = (
            now.active_day
            if any(d.key == now.active_day for d in before.days)
            else before.active_day
        )
        payload = before.model_copy(update={"active_day": active_day})
        dumped = payload.model_dump(mode="json")
        restored = restored.model_copy(
            update={"payload": dumped, "anchors": open_day_anchors(restored.anchors, dumped)}
        )
    await ops.patch(restored, refs, undoable=False)
    return True


async def switch_day(ops: StageOps, screen: StageScreen, day_key: object) -> bool:
    """Open another day's tab. False when ``screen`` has no such day."""
    itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
    keys = [d.key for d in itinerary.days]
    if not isinstance(day_key, str) or day_key not in keys:
        return False
    payload = itinerary.model_copy(update={"active_day": day_key}).model_dump(mode="json")
    anchors = open_day_anchors(screen.anchors, payload)
    await ops.patch(
        screen.model_copy(update={"payload": payload, "anchors": anchors}), [], undoable=False
    )
    await ops.nav(
        "switch_tab",
        day_key,
        f"→ Day {keys.index(day_key) + 1}",
        screen_id=screen.screen_id,
    )
    return True


def screen_subject(screen: StageScreen) -> str:
    """What a deep dive is about: its area or place anchor, else its title."""
    for anchor in screen.anchors:
        if anchor.entity_type in ("area", "place"):
            return anchor.label
    return screen.title


async def pin_screen(ops: StageOps, screen: StageScreen, *, pinned: bool) -> bool:
    """Pin or unpin a screen; a pinned deep dive also sets the user's basecamp.

    False when the screen is no longer in the store.
    """
    if not await ops.store.set_pinned(ops.user_id, screen.screen_id, pinned):
        return False
    updated = screen.model_copy(update={"pinned": pinned})
    if screen.template == "deep_dive_reader":
        reader = DeepDiveReaderPayload.model_validate(screen.payload)
        payload = reader.model_copy(update={"pinned": pinned}).model_dump(mode="json")
        updated = updated.model_copy(update={"payload": payload})
        subject = screen_subject(screen)
        if pinned:
            ops.basecamp = subject
        elif ops.basecamp == subject:
            ops.basecamp = None
    await ops.patch(updated, [], undoable=False)
    return True


def area_of_anchor(anchor: VoiceAnchor | None) -> str | None:
    """The Kyoto area slug an area anchor stands for; None for anything else."""
    if anchor is None or anchor.entity_type != "area":
        return None
    return anchor.entity_id if anchor.entity_id in AREAS_BY_ID else find_area(anchor.label)


async def pin_area(ops: StageOps, slug: str, active: StageScreen | None = None) -> None:
    """Pin ``slug`` as the basecamp, the way the reader's Pin toggle does.

    The area's reader is pinned (the active one, else the latest one in recent) so its toggle
    shows pinned; ``ops.basecamp`` is set either way.
    """
    area = AREAS_BY_ID[slug]
    reader = active if active is not None else await ops.active()
    if (
        reader is None
        or reader.template != "deep_dive_reader"
        or (find_area(screen_subject(reader)) != slug)
    ):
        reader = None
        for summary in await ops.recent():
            if summary.template == "deep_dive_reader" and find_area(summary.title) == slug:
                reader = await ops.store.get(ops.user_id, summary.screen_id)
                break
    if reader is not None:
        await pin_screen(ops, reader, pinned=True)
    ops.basecamp = area.name


def meal_anchors(screen: StageScreen | None) -> list[VoiceAnchor]:
    """The open day's meal stops, for "lunch": none unless ``screen`` is an itinerary."""
    if screen is None or screen.template != "itinerary_timeline":
        return []
    itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
    day = next((d for d in itinerary.days if d.key == itinerary.active_day), None)
    if day is None:
        return []
    return [
        VoiceAnchor(ref=s.anchor_ref, entity_type="slot", entity_id=s.slot_id, label=s.title)
        for s in day.slots
        if s.kind == "meal"
    ]


def describe_stops(screen: StageScreen | None, refs: list[str]) -> str:
    """A spoken line about the stops ``refs`` point at on the open day, from the screen."""
    if screen is None or screen.template != "itinerary_timeline":
        return ""
    itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
    day = next((d for d in itinerary.days if d.key == itinerary.active_day), None)
    if day is None:
        return ""
    lines = [
        f"{s.title} is at {s.start} for {s.duration_min} minutes."
        for ref in refs[:2]
        for s in day.slots
        if s.anchor_ref == ref
    ]
    return " ".join(lines)
