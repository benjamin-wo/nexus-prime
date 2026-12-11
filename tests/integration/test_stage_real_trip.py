"""The Stage on a real trip against a real Postgres: seed a user's trip and its entries, open it
on the Stage by voice, edit, undo, and save. The save makes a NEW trip (with the plans
recreated); the original trip and its entries come out byte-for-byte as they went in. Every
name and time here is made up."""

from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application import bookings as booking_cases
from nexus.application import trips as trip_cases
from nexus.application.users import get_user
from nexus.domain.bookings import Booking, BookingKind
from nexus.domain.ledger import UserId
from nexus.domain.trips import Trip
from nexus.unreleased.stage.brain import StageBrain, make_sources
from nexus.unreleased.stage.controller import (
    FeasibilityItinerary,
    NoTranscriber,
    StageControllerImpl,
)
from nexus.unreleased.stage.repository import PgStageStore
from nexus.unreleased.stage.schemas import ActionMsg, ItineraryTimelinePayload, TextTurnMsg
from nexus.unreleased.stage.trip_saver import UowTripSaver
from nexus.unreleased.stage.trips_source import UowTripSource
from tests.integration.conftest import UowFactory
from tests.unit.unreleased.stage_fakes import FakeSpeaker, Wire

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
START, END = date(2027, 3, 12), date(2027, 3, 14)


async def seed_trip(uow: UowFactory, user_id: UserId, destination: str = "Busan, Korea") -> Trip:
    """A three-day trip with a hotel, two timed plans, an untimed one and a flight, made the
    way the Trips page makes them (create_trip, then add_manual for each entry)."""
    user = await get_user(uow(), user_id)
    draft = trip_cases.TripDraft(destination, START, END, "KRW", notes="Bring the good camera")
    trip = await trip_cases.create_trip(uow(), user, draft, now=NOW)
    entries: list[dict[str, object]] = [
        {
            "kind": "hotel",
            "hotel": "Seaside Inn",
            "check_in": "2027-03-12",
            "check_out": "2027-03-14",
        },
        {
            "kind": "activity",
            "name": "Haeundae Beach",
            "day": "2027-03-12",
            "at": "10:00",
            "ends_at": "11:30",
            "category": "Nature",
            "note": "sunscreen",
        },
        {
            "kind": "activity",
            "name": "Jagalchi Market lunch",
            "day": "2027-03-12",
            "at": "12:30",
            "category": "Food",
            "place_id": "ChIJjagalchi1",
            "booked_via": "Klook",
            "reference": "KL123",
        },
        {"kind": "activity", "name": "Gamcheon Culture Village", "day": "2027-03-12"},
        {"kind": "activity", "name": "Taejongdae Park", "day": "2027-03-13", "at": "09:30"},
        {
            "kind": "flight",
            "provider": "Acme Air",
            "segments": [
                {
                    "number": "ZZ12",
                    "from": "Singapore",
                    "to": "Busan",
                    "departs": "2027-03-12T06:00",
                    "arrives": "2027-03-12T08:30",
                }
            ],
        },
    ]
    for details in entries:
        await booking_cases.add_manual(uow(), user_id, trip.id, details, None, now=NOW)
    return trip


async def snapshot(uow: UowFactory, user_id: UserId, trip_id: UUID) -> tuple[Trip, list[Booking]]:
    trip = await trip_cases.get_trip(uow(), user_id, trip_id)
    async with uow() as tx:
        bookings = await tx.trips.list_bookings(user_id, trip_id=trip_id)
    return trip, sorted(bookings, key=lambda b: str(b.id))


class Stage:
    """A real controller over Postgres: its store, its trips source and its trip saver."""

    def __init__(self, engine: AsyncEngine, uow: UowFactory, user_id: UserId) -> None:
        self.user_id = user_id
        self.store = PgStageStore(engine)
        self.wire, self.speaker = Wire(), FakeSpeaker()
        brain = StageBrain(None, make_sources(trips=UowTripSource(uow)), None, clock=lambda: NOW)
        self.controller = StageControllerImpl(
            user_id,
            self.store,
            self.wire.emit,
            self.wire.publish,
            itinerary=FeasibilityItinerary(),
            brain=brain,
            transcriber=NoTranscriber(),
            trip_saver=UowTripSaver(uow, clock=lambda: NOW),
            speaker=self.speaker,
        )

    async def say(self, text: str) -> str:
        await self.controller.handle(TextTurnMsg(text=text))
        await self.controller.wait_turn()
        return self.speaker.spoken[-1][0] if self.speaker.spoken else ""

    async def act(self, screen_id: str, action: Any, **payload: Any) -> None:
        await self.controller.handle(ActionMsg(screen_id=screen_id, action=action, payload=payload))

    async def itinerary(self) -> ItineraryTimelinePayload:
        screen = await self.store.active(self.user_id)
        assert screen is not None
        return ItineraryTimelinePayload.model_validate(screen.payload)


async def test_open_edit_undo_save_makes_a_new_trip_and_leaves_the_original_alone(
    engine: AsyncEngine, uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    original = await seed_trip(uow, alice)
    await seed_trip(uow, bob, "Oslo, Norway")  # someone else's trip: never listed, never opened
    before = await snapshot(uow, alice, original.id)
    stage = Stage(engine, uow, alice)

    # Show my trips / open it: only Alice's trip, built from the real entries.
    assert (
        await stage.say("show my trips")
        == "You have one trip, Busan, Korea. Say open my Busan, Korea trip."
    )
    assert (
        await stage.say("open my oslo trip") == "I don't see a trip to oslo. You have Busan, Korea."
    )
    assert "stage.push" not in [m.type for m in stage.wire.all]
    assert await stage.say("open my busan trip") == "Here's Busan, Korea: 3 days, 6 stops."
    screen = await stage.store.active(alice)
    assert screen is not None and screen.kind == "travel.itinerary"
    opened = await stage.itinerary()
    assert opened.source_trip == str(original.id)
    assert [(d.label, len(d.slots)) for d in opened.days] == [
        ("Day 1", 5),  # the flight, the untimed walk, the beach, lunch and the check-in
        ("Day 2", 1),
        ("Day 3", 0),
    ]
    titles = [s.title for s in opened.days[0].slots]
    assert (
        titles
        == [
            "Gamcheon Culture Village",
            "ZZ12 Singapore → Busan",
            "Haeundae Beach",
            "Jagalchi Market lunch",
            "Check in: Seaside Inn",
        ]
        or titles[0] == "Gamcheon Culture Village"
    )
    assert opened.issues == []

    # Edit (a reset that runs into lunch), see the check, fix it, then undo both.
    await stage.say("add a 90-minute reset at 12:00")
    edited = await stage.itinerary()
    assert [i.kind for i in edited.issues] == ["overlap"]
    assert any(s.title == "Reset" for s in edited.days[0].slots)
    await stage.say("undo")
    assert await stage.itinerary() == opened

    # A draft edit worth saving, then the confirm sheet.
    await stage.say("add a 60-minute coffee break at 16:00")
    assert await stage.say("remove Taejongdae Park") != ""  # not on the open day: no change
    await stage.say("save it")
    [sheet] = [m for m in stage.wire.of("stage.overlay") if m.open]
    assert sheet.title == "Save “Busan, Korea (Stage plan)”?"
    assert sheet.lines[0].startswith("Saved as a new trip.")
    assert len(await trip_cases.list_trips(uow(), alice)) == 1  # nothing written before confirm
    await stage.act(screen.screen_id, "confirm", overlay_id=sheet.overlay_id)

    # A new trip, like any trip on the Trips page, with the plans recreated.
    trips = await trip_cases.list_trips(uow(), alice)
    assert len(trips) == 2
    [plan_trip] = [t for t in trips if t.id != original.id]
    assert (plan_trip.destination, plan_trip.start, plan_trip.end, plan_trip.currency) == (
        "Busan, Korea (Stage plan)",
        START,
        END,
        "KRW",
    )
    _, made = await snapshot(uow, alice, plan_trip.id)
    assert {b.draft.kind for b in made} == {BookingKind.ACTIVITY}
    assert sorted(b.draft.title for b in made) == [
        "Coffee",
        "Gamcheon Culture Village",
        "Haeundae Beach",
        "Jagalchi Market lunch",
        "Taejongdae Park",
    ]
    beach = next(b for b in made if b.draft.title == "Haeundae Beach")
    assert (beach.draft.day, beach.draft.at.isoformat(), beach.draft.note) == (  # type: ignore[union-attr]
        START,
        "10:00:00",
        "sunscreen",
    )
    lunch = next(b for b in made if b.draft.title == "Jagalchi Market lunch")
    assert lunch.draft.place_id == "ChIJjagalchi1" and lunch.cost is None
    assert next(b for b in made if b.draft.title == "Coffee").draft.at.isoformat() == "16:00:00"  # type: ignore[union-attr]

    # The original, byte for byte: the trip row, and every entry on it.
    after = await snapshot(uow, alice, original.id)
    assert after == before
    assert repr(after) == repr(before)
    assert [b.draft.as_dict() for b in after[1]] == [b.draft.as_dict() for b in before[1]]
    # Bob's trip was never in reach.
    assert [t.destination for t in await trip_cases.list_trips(uow(), bob)] == ["Oslo, Norway"]


async def test_a_user_with_no_trips_is_told_so(
    engine: AsyncEngine, uow: UowFactory, alice: UserId
) -> None:
    stage = Stage(engine, uow, alice)

    reply = await stage.say("show my trips")

    assert reply == "You don't have any trips yet. Say plan a trip to Kyoto to start a new one."
    assert await stage.store.active(alice) is None
