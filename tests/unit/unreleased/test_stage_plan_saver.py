"""Saving a Stage plan that came from a real trip: a NEW trip with its plans recreated through
the trips use cases; the original trip and its entries are never written."""

from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest

from nexus.domain.bookings import Booking, BookingKind
from nexus.domain.ledger import Role, User, UserId
from nexus.unreleased.stage.feasibility import check_trip
from nexus.unreleased.stage.plan_saver import save_plan_trip
from nexus.unreleased.stage.schemas import ItineraryDay, ItinerarySlot, ItineraryTimelinePayload
from nexus.unreleased.stage.trip_itinerary import itinerary_from_trip

from .stage_fakes import USER
from .trip_fakes import FakeTripRepo, FakeUow, busan, flight

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
USER_ROW = User(
    id=USER,
    telegram_user_id=1,
    telegram_chat_id=None,
    timezone="Asia/Singapore",
    home_currency="SGD",
    role=Role.OWNER,
    created_at=NOW,
)


class World:
    """The busan trip (and a flight and hotel on it) in an in-memory repository."""

    def __init__(self) -> None:
        self.trip, entries = busan()
        self.entries = [
            *entries,
            flight(self.trip, "ZZ12", "Singapore", "Busan", "2027-03-12T06:00", "2027-03-12T08:30"),
        ]
        self.repo = FakeTripRepo([self.trip], self.entries)

    def uow(self) -> FakeUow:
        return FakeUow(self.repo)

    async def screen(self) -> ItineraryTimelinePayload:
        return await check_trip(itinerary_from_trip(self.trip, self.entries), None)

    def new_trips(self) -> list[Any]:
        return [t for t in self.repo.trips.values() if t.id != self.trip.id]

    def entries_of(self, trip_id: UUID) -> list[Booking]:
        return [b for b in self.repo.bookings.values() if b.trip_id == trip_id]


async def save(world: World, screen: ItineraryTimelinePayload, title: str = "Busan (Stage plan)"):  # type: ignore[no-untyped-def]
    return await save_plan_trip(world.uow, USER_ROW, title, screen, now=NOW)  # type: ignore[arg-type]


async def test_saving_makes_a_new_trip_with_the_same_dates_and_the_plans_recreated() -> None:
    world = World()
    saved = await save(world, await world.screen())

    assert world.new_trips() == [saved]
    assert (saved.destination, saved.start, saved.end, saved.currency) == (
        "Busan (Stage plan)",
        world.trip.start,
        world.trip.end,
        "KRW",
    )
    plans = world.entries_of(saved.id)
    # Plans are recreated (not just noted); real flights and hotel stays are left on the
    # original so their reminders are not sent twice.
    assert {b.draft.kind for b in plans} == {BookingKind.ACTIVITY}
    assert sorted(b.draft.title for b in plans) == [
        "BIFF Square snacks",
        "Gamcheon Culture Village",
        "Haeundae Beach",
        "Jagalchi Market lunch",
        "Taejongdae Park",
    ]
    haeundae = next(b for b in plans if b.draft.title == "Haeundae Beach")
    assert (haeundae.draft.day, haeundae.draft.at, haeundae.draft.ends_at) == (
        world.trip.start,
        datetime(2027, 3, 12, 10, 0).time(),
        datetime(2027, 3, 12, 11, 30).time(),
    )
    jagalchi = next(b for b in plans if b.draft.title == "Jagalchi Market lunch")
    assert jagalchi.draft.place_id == "ChIJjagalchi1"
    assert jagalchi.cost is None and jagalchi.transaction_id is None
    gamcheon = next(b for b in plans if b.draft.title == "Gamcheon Culture Village")
    assert gamcheon.draft.at is None  # it had no time, and the screen did not pin one


async def test_the_edits_on_the_screen_are_what_gets_saved() -> None:
    world = World()
    screen = await world.screen()
    day1 = screen.days[0]
    haeundae = next(s for s in day1.slots if s.title == "Haeundae Beach")
    added = ItinerarySlot(
        slot_id="day_1_add_ab12cd",
        anchor_ref="#9",
        start="15:30",
        duration_min=90,
        title="Reset",
        kind="reset",
        fixed_start=True,
    )
    # Removed Haeundae, moved the untimed Gamcheon to the end, added a reset at 15:30, and
    # pinned the lunch to 13:45 (a fix).
    slots = [
        (s.model_copy(update={"start": "13:45", "fixed_start": True}) if s.kind == "meal" else s)
        for s in day1.slots
        if s.slot_id != haeundae.slot_id
    ]
    gamcheon = slots.pop(0)
    edited_day = ItineraryDay(
        key=day1.key, label=day1.label, date=day1.date, slots=[*slots, gamcheon, added]
    )
    edited = screen.model_copy(update={"days": [edited_day, *screen.days[1:]]})

    saved = await save(world, edited)

    day_one = sorted(
        (b for b in world.entries_of(saved.id) if b.draft.day == world.trip.start),
        key=lambda b: b.draft.order or 0,
    )
    assert [(b.draft.title, b.draft.order) for b in day_one] == [
        ("Jagalchi Market lunch", 0),
        ("Gamcheon Culture Village", 1),
        ("Reset", 2),
    ]
    lunch, _, reset = day_one
    assert lunch.draft.at is not None
    assert (lunch.draft.at.strftime("%H:%M"), lunch.draft.ends_at) == (
        "13:45",
        datetime(2027, 3, 12, 14, 45).time(),
    )
    assert (reset.draft.at, reset.draft.ends_at, reset.draft.category) == (
        datetime(2027, 3, 12, 15, 30).time(),
        datetime(2027, 3, 12, 17, 0).time(),
        None,
    )


async def test_the_original_trip_and_its_entries_are_never_written() -> None:
    world = World()
    trip_before, entries_before = world.trip, list(world.repo.bookings.values())
    original_ids = {world.trip.id, *(b.id for b in entries_before)}

    saved = await save(world, await world.screen())

    assert world.repo.trips[world.trip.id] == trip_before
    assert [world.repo.bookings[b.id] for b in entries_before] == entries_before
    assert saved.id != world.trip.id
    written = [w for w in world.repo.writes if any(str(i) in w for i in original_ids)]
    assert written == []  # no insert, update, move or delete named the original or an entry
    assert not any(w.startswith("update_trip") for w in world.repo.writes)


async def test_a_failed_save_leaves_no_half_made_trip_and_no_orphan_plans() -> None:
    world = World()
    real_insert = world.repo.insert_booking
    count = 0

    async def flaky(booking: Booking) -> bool:
        nonlocal count
        count += 1
        if count == 3:
            raise RuntimeError("db down")
        return await real_insert(booking)

    world.repo.insert_booking = flaky  # type: ignore[method-assign]
    before = dict(world.repo.bookings)

    with pytest.raises(RuntimeError):
        await save(world, await world.screen())

    assert world.new_trips() == []
    assert world.repo.bookings == before  # the plans made before the failure were taken back
    assert world.trip.id in world.repo.trips


async def test_a_screen_not_opened_from_a_trip_is_refused() -> None:
    world = World()
    screen = (await world.screen()).model_copy(update={"source_trip": None})
    with pytest.raises(ValueError, match="not opened from a trip"):
        await save(world, screen)


async def test_another_users_trip_id_cannot_be_saved_from() -> None:
    world = World()
    screen = (await world.screen()).model_copy(update={"source_trip": str(uuid4())})
    other = replace(USER_ROW, id=UserId(uuid4()))
    with pytest.raises(Exception, match="no trip"):
        await save_plan_trip(world.uow, other, "x", screen, now=NOW)  # type: ignore[arg-type]
    assert world.new_trips() == []
