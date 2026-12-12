"""Fakes and Kyoto fixtures shared by the Stage controller and ops tests."""

import uuid
from datetime import UTC, datetime
from typing import Any

from nexus.domain.ledger import UserId
from nexus.unreleased.stage.controller import LegTime
from nexus.unreleased.stage.ops import StageOps
from nexus.unreleased.stage.schemas import (
    DeepDiveReaderPayload,
    FeasibilityIssue,
    ItineraryDay,
    ItinerarySlot,
    ItineraryTimelinePayload,
    MoodboardItem,
    ReaderSection,
    ServerMessage,
    StageScreen,
    StageSummary,
    VisualMoodboardPayload,
    VoiceAnchor,
)

USER = UserId(uuid.UUID("00000000-0000-0000-0000-0000000000a1"))

AREAS = ["Higashiyama", "Okazaki", "Arashiyama", "Nakagyo"]


class FakeStore:
    """A tiny in-memory StageStore for one user."""

    def __init__(self) -> None:
        self.screens: dict[str, StageScreen] = {}
        self.active_id: str | None = None
        self.pinned: dict[str, bool] = {}
        self.dismissed: list[str] = []
        self.events: list[tuple[str, str, int | None]] = []
        self.fail_get = False

    async def active(self, user_id: UserId) -> StageScreen | None:
        return self.screens.get(self.active_id) if self.active_id else None

    async def recent(self, user_id: UserId, limit: int = 15) -> list[StageSummary]:
        shown = sorted(
            self.screens.values(), key=lambda s: (not s.pinned, -s.created_at.timestamp())
        )
        return [
            StageSummary(
                screen_id=s.screen_id,
                template=s.template,
                title=s.title,
                crumb=s.crumb,
                pinned=s.pinned,
                created_at=s.created_at,
            )
            for s in shown[:limit]
        ]

    async def get(self, user_id: UserId, screen_id: str) -> StageScreen | None:
        if self.fail_get:
            raise RuntimeError("db down")
        return self.screens.get(screen_id)

    async def save(self, user_id: UserId, screen: StageScreen, *, active: bool = True) -> None:
        self.screens[screen.screen_id] = screen
        if active:
            self.active_id = screen.screen_id

    async def set_pinned(self, user_id: UserId, screen_id: str, pinned: bool) -> bool:
        if screen_id not in self.screens:
            return False
        self.pinned[screen_id] = pinned
        self.screens[screen_id] = self.screens[screen_id].model_copy(update={"pinned": pinned})
        return True

    async def dismiss(self, user_id: UserId, screen_id: str) -> None:
        self.dismissed.append(screen_id)
        if self.active_id == screen_id:
            self.active_id = None

    async def log_event(
        self, user_id: UserId, screen_id: str, event: str, dwell_ms: int | None
    ) -> None:
        self.events.append((screen_id, event, dwell_ms))


class Wire:
    """Records what a controller emitted (this socket) and published (all sockets), in order."""

    def __init__(self) -> None:
        # Typed loosely so tests can read fields of the one message type they expect.
        self.emitted: list[Any] = []
        self.published: list[Any] = []
        self.all: list[Any] = []

    async def emit(self, message: ServerMessage) -> None:
        self.emitted.append(message)
        self.all.append(message)

    async def publish(self, message: ServerMessage) -> None:
        self.published.append(message)
        self.all.append(message)

    def of(self, kind: str) -> list[Any]:
        return [m for m in self.all if m.type == kind]

    def clear(self) -> None:
        self.emitted.clear()
        self.published.clear()
        self.all.clear()


class FakeSpeaker:
    def __init__(self) -> None:
        self.spoken: list[tuple[str, str]] = []
        self.stops = 0

    async def speak(self, text: str, turn_id: str) -> None:
        self.spoken.append((text, turn_id))

    async def stop(self) -> None:
        self.stops += 1


class FakeSaver:
    def __init__(self) -> None:
        self.calls: list[tuple[UserId, str, ItineraryTimelinePayload]] = []
        self.fail = False

    async def save_draft(
        self, user_id: UserId, title: str, itinerary: ItineraryTimelinePayload
    ) -> str:
        if self.fail:
            raise RuntimeError("trips down")
        self.calls.append((user_id, title, itinerary))
        return "trip_1"


# --- Fixtures -----------------------------------------------------------------------------


def moodboard(screen_id: str = "scr_mood") -> StageScreen:
    items = [
        MoodboardItem(anchor_ref=f"#{i}", title=name, subtitle=f"{name}, Kyoto")
        for i, name in enumerate(AREAS, start=1)
    ]
    anchors = [
        VoiceAnchor(ref=f"#{i}", entity_type="area", entity_id=f"area_{i}", label=name)
        for i, name in enumerate(AREAS, start=1)
    ]
    return StageScreen(
        screen_id=screen_id,
        template="visual_moodboard",
        title="Kyoto in March",
        glasses_chip="4 areas for quiet mornings",
        crumb="Moodboard",
        anchors=anchors,
        payload=VisualMoodboardPayload(items=items).model_dump(mode="json"),
        created_at=datetime(2026, 3, 1, 9, 0, tzinfo=UTC),
    )


def reader(screen_id: str = "scr_reader") -> StageScreen:
    payload = DeepDiveReaderPayload(
        subtitle="Museums, canal and quiet coffee",
        source_label="Wikivoyage, Google Places",
        sections=[
            ReaderSection(anchor_ref="#1", heading="Before 8 am", summary="Canal walk", body="...")
        ],
        pin_label="Pin Okazaki as basecamp",
    )
    return StageScreen(
        screen_id=screen_id,
        template="deep_dive_reader",
        title="Okazaki",
        glasses_chip="Okazaki: walkable before 8",
        crumb="Okazaki",
        anchors=[
            VoiceAnchor(ref="#1", entity_type="section", entity_id="sec_1", label="Before 8 am"),
            VoiceAnchor(ref="#2", entity_type="area", entity_id="area_2", label="Okazaki"),
        ],
        payload=payload.model_dump(mode="json"),
        created_at=datetime(2026, 3, 1, 9, 5, tzinfo=UTC),
    )


# Day 1: Lunch is fixed at 12:00; Kiyomizu-dera (with its indoor rain swap) comes after it.
SLOT_STARTS = ["08:00", "09:00", "09:45", "10:30", "13:30", "15:30"]


def day_one() -> ItineraryDay:
    spec: list[tuple[str, str, str, str, bool, str | None]] = [
        ("s1", "Nanzen-ji", "sight", "08:00", False, None),
        ("s2", "Keage Incline", "walk", "09:00", False, None),
        ("s3", "Coffee at Okazaki", "cafe", "09:45", False, None),
        ("s4", "Lunch", "meal", "12:00", True, None),
        ("s5", "Kiyomizu-dera", "sight", "13:30", False, "Kyoto National Museum"),
        ("s6", "Nishiki Market", "shopping", "15:30", False, None),
    ]
    slots = [
        ItinerarySlot(
            slot_id=slot_id,
            anchor_ref=f"#{i}",
            start=start,
            duration_min=60,
            title=title,
            kind=kind,
            fixed_start=fixed,
            rain_swap=rain,
        )
        for i, (slot_id, title, kind, start, fixed, rain) in enumerate(spec, start=1)
    ]
    return ItineraryDay(key="day_1", label="Day 1 · Okazaki & Higashiyama", slots=slots)


def day_two() -> ItineraryDay:
    slots = [
        ItinerarySlot(
            slot_id="t1",
            anchor_ref="#7",
            start="08:30",
            duration_min=90,
            title="Tenryu-ji",
            kind="sight",
        ),
        ItinerarySlot(
            slot_id="t2",
            anchor_ref="#8",
            start="10:30",
            duration_min=60,
            title="Bamboo grove walk",
            kind="walk",
        ),
    ]
    return ItineraryDay(key="day_2", label="Day 2 · Arashiyama", slots=slots)


def itinerary_screen(screen_id: str = "scr_trip") -> StageScreen:
    days = [day_one(), day_two()]
    payload = ItineraryTimelinePayload(city="Kyoto", days=days, active_day="day_1")
    anchors = [
        VoiceAnchor(ref=s.anchor_ref, entity_type="slot", entity_id=s.slot_id, label=s.title)
        for d in days
        for s in d.slots
    ]
    return StageScreen(
        screen_id=screen_id,
        template="itinerary_timeline",
        title="Kyoto, 4 days",
        glasses_chip="Day 1: 6 stops",
        crumb="Day 1",
        anchors=anchors,
        payload=payload.model_dump(mode="json"),
        created_at=datetime(2026, 3, 1, 9, 10, tzinfo=UTC),
    )


class FakeItinerary:
    """Reorders for real; check_day pins non-fixed slots to SLOT_STARTS and flags lunch."""

    def __init__(self) -> None:
        self.leg_times: list[LegTime | None] = []

    async def check_day(
        self, day: ItineraryDay, leg_time: LegTime | None
    ) -> tuple[ItineraryDay, list[FeasibilityIssue]]:
        self.leg_times.append(leg_time)
        slots = [
            s if s.fixed_start else s.model_copy(update={"start": SLOT_STARTS[i]})
            for i, s in enumerate(day.slots)
        ]
        issues: list[FeasibilityIssue] = []
        for i, slot in enumerate(slots):
            if (
                slot.fixed_start
                and slot.start == "12:00"
                and i > 0
                and slots[i - 1].slot_id == "s5"
            ):
                issues.append(
                    FeasibilityIssue(
                        day_key=day.key,
                        slot_id=slot.slot_id,
                        kind="transit_gap",
                        message="38 min transit; only 7 min before 12:00 Lunch",
                        suggested_start="12:45",
                    )
                )
        return day.model_copy(update={"slots": slots}), issues

    def move_slot(self, day: ItineraryDay, slot_id: str, new_index: int) -> ItineraryDay:
        slots = list(day.slots)
        moving = next(s for s in slots if s.slot_id == slot_id)
        slots.remove(moving)
        slots.insert(max(0, min(new_index, len(slots))), moving)
        base = int(day.slots[0].anchor_ref.lstrip("#"))
        slots = [s.model_copy(update={"anchor_ref": f"#{base + i}"}) for i, s in enumerate(slots)]
        return day.model_copy(update={"slots": slots})

    def apply_fix(self, day: ItineraryDay, slot_id: str, new_start: str) -> ItineraryDay:
        slots = [
            s.model_copy(update={"start": new_start}) if s.slot_id == slot_id else s
            for s in day.slots
        ]
        return day.model_copy(update={"slots": slots})


def make_ops(
    store: FakeStore | None = None, wire: Wire | None = None, **kwargs: Any
) -> tuple[StageOps, FakeStore, Wire]:
    store = store if store is not None else FakeStore()
    wire = wire if wire is not None else Wire()
    return StageOps(USER, store, wire.emit, wire.publish, **kwargs), store, wire


def slot_starts(screen: StageScreen) -> list[tuple[str, str]]:
    payload = ItineraryTimelinePayload.model_validate(screen.payload)
    return [(s.slot_id, s.start) for s in payload.days[0].slots]
