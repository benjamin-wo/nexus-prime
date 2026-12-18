"""Trip stops get coordinates in the background: saving the stops only queues a job, the
sweep asks Wikipedia (a fake here), and a failure leaves the stops exactly as they were."""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application import stop_places as places
from nexus.application import trips as trip_cases
from nexus.application.destination_photos import PhotoSourceError
from nexus.domain.trips import Stop
from nexus.infra.db.tables import jobs, trips
from tests.integration.conftest import UowFactory
from tests.integration.test_email import person

pytestmark = pytest.mark.integration

NOW = datetime(2026, 10, 6, 9, tzinfo=UTC)
KNOWN = {"kyoto": (35.0116, 135.768), "osaka": (34.69, 135.5)}


class FakeLocator:
    def __init__(self) -> None:
        self.asked: list[tuple[str, str | None]] = []
        self.fail = False
        self.broken: set[str] = set()  # names Wikipedia always errors for

    async def locate(self, name: str, context: str | None) -> tuple[float, float] | None:
        self.asked.append((name, context))
        if self.fail or name in self.broken:
            raise PhotoSourceError("busy")
        return KNOWN.get(name.casefold())


@pytest.fixture(autouse=True)
def fresh_names() -> None:
    places.forget_found()


def draft(destination: str = "Japan") -> trip_cases.TripDraft:
    return trip_cases.TripDraft(
        destination=destination, start=date(2026, 11, 10), end=date(2026, 11, 20), currency="JPY"
    )


def route() -> list[Stop]:
    return [
        Stop("Kyoto", date(2026, 11, 10), date(2026, 11, 15)),
        Stop("Osaka", date(2026, 11, 15), date(2026, 11, 20)),
    ]


async def stops_of(uow: UowFactory, user_id, trip_id) -> tuple[Stop, ...]:  # type: ignore[no-untyped-def]
    return (await trip_cases.get_trip(uow(), user_id, trip_id)).stops


async def test_saving_stops_only_queues_the_lookup(uow: UowFactory, engine: AsyncEngine) -> None:
    user = await person(uow)
    trip = await trip_cases.create_trip(uow(), user, draft(), now=NOW)
    saved = await trip_cases.set_stops(uow(), user, trip.id, route(), now=NOW)
    assert [(s.lat, s.lon) for s in saved.stops] == [(None, None)] * 2  # saved at once
    async with engine.connect() as db:
        queued = await db.execute(select(jobs.c.kind).where(jobs.c.kind == places.STOPS_JOB))
        assert queued.all()


async def test_the_sweep_places_the_stops_and_keeps_them(uow: UowFactory) -> None:
    user = await person(uow)
    trip = await trip_cases.create_trip(uow(), user, draft("Japan, Korea"), now=NOW)
    await trip_cases.set_stops(uow(), user, trip.id, route(), now=NOW)
    locator = FakeLocator()
    assert await places.sweep(uow, locator, now=NOW) == 1
    assert locator.asked == [("Kyoto", "Japan"), ("Osaka", "Japan")]  # the first place there
    stops = await stops_of(uow, user.id, trip.id)
    assert [(s.lat, s.lon) for s in stops] == [KNOWN["kyoto"], KNOWN["osaka"]]
    assert [(s.name, s.start, s.end) for s in stops] == [(s.name, s.start, s.end) for s in route()]

    # Idempotent: nothing is left to look up.
    assert await places.sweep(uow, locator, now=NOW) == 0
    assert len(locator.asked) == 2

    # Re-saving the list, changing a day, or editing the trip keeps where they are.
    moved = [
        Stop("Kyoto", date(2026, 11, 10), date(2026, 11, 16)),
        Stop("Osaka", date(2026, 11, 16), date(2026, 11, 20)),
    ]
    again = await trip_cases.set_stops(uow(), user, trip.id, moved, now=NOW)
    assert [(s.lat, s.lon) for s in again.stops] == [KNOWN["kyoto"], KNOWN["osaka"]]
    edited = await trip_cases.update_trip(uow(), user, trip.id, trip_cases.draft_of(again), now=NOW)
    assert [(s.lat, s.lon) for s in edited.stops] == [KNOWN["kyoto"], KNOWN["osaka"]]
    assert await places.sweep(uow, locator, now=NOW) == 0
    assert len(locator.asked) == 2


async def test_a_new_name_is_looked_up_and_old_trips_are_filled_in(uow: UowFactory) -> None:
    user = await person(uow)
    old = await trip_cases.create_trip(uow(), user, draft(), now=NOW)
    # A trip saved before coordinates existed: stops without any.
    await trip_cases.set_stops(uow(), user, old.id, route()[:1], now=NOW)
    other = await trip_cases.create_trip(uow(), user, draft("Japan"), now=NOW)
    await trip_cases.set_stops(uow(), user, other.id, route()[:1], now=NOW)
    locator = FakeLocator()
    assert await places.sweep(uow, locator, now=NOW) == 2
    assert [a[0] for a in locator.asked] == ["Kyoto"]  # the same name is asked about once
    assert (await stops_of(uow, user.id, other.id))[0].lat == KNOWN["kyoto"][0]

    renamed = [Stop("Osaka", date(2026, 11, 10), date(2026, 11, 15))]
    await trip_cases.set_stops(uow(), user, old.id, renamed, now=NOW)
    assert (await stops_of(uow, user.id, old.id))[0].lat is None  # a different place
    assert await places.sweep(uow, locator, now=NOW) == 1
    assert (await stops_of(uow, user.id, old.id))[0].lat == KNOWN["osaka"][0]


async def test_a_name_wikipedia_doesnt_know_waits_before_being_asked_again(
    uow: UowFactory,
) -> None:
    user = await person(uow)
    trip = await trip_cases.create_trip(uow(), user, draft(), now=NOW)
    odd = [Stop("Day trip", date(2026, 11, 10), date(2026, 11, 12))]
    await trip_cases.set_stops(uow(), user, trip.id, odd, now=NOW)
    locator = FakeLocator()
    assert await places.sweep(uow, locator, now=NOW) == 1
    stop = (await stops_of(uow, user.id, trip.id))[0]
    assert (stop.lat, stop.lon, stop.looked) == (None, None, NOW.date())
    places.forget_found()
    assert await places.sweep(uow, locator, now=NOW + timedelta(days=1)) == 0
    assert await places.sweep(uow, locator, now=NOW + timedelta(days=4)) == 1
    assert len(locator.asked) == 2


async def test_wikipedia_failing_leaves_the_stops_as_they_were(
    uow: UowFactory, engine: AsyncEngine
) -> None:
    user = await person(uow)
    trip = await trip_cases.create_trip(uow(), user, draft(), now=NOW)
    await trip_cases.set_stops(uow(), user, trip.id, route(), now=NOW)
    before = await stops_of(uow, user.id, trip.id)
    async with engine.connect() as db:
        stamp: datetime = (await db.execute(select(trips.c.updated_at))).scalar_one()
    locator = FakeLocator()
    locator.fail = True
    assert await places.sweep(uow, locator, now=NOW) == 1
    after = await stops_of(uow, user.id, trip.id)
    assert [(s.lat, s.lon) for s in after] == [(None, None)] * 2  # nothing placed or lost
    assert [(s.name, s.start, s.end) for s in after] == [(s.name, s.start, s.end) for s in before]
    assert [s.failed for s in after] == [1, 1]  # but noted, so it waits before the next try
    locator.fail = False
    assert await places.sweep(uow, locator, now=NOW) == 0  # not at once
    assert await places.sweep(uow, locator, now=NOW + timedelta(days=1)) == 1  # a day later
    placed = await stops_of(uow, user.id, trip.id)
    assert [s.lat for s in placed] == [KNOWN["kyoto"][0], KNOWN["osaka"][0]]
    async with engine.connect() as db:  # filling in places isn't an edit
        assert (await db.execute(select(trips.c.updated_at))).scalar_one() == stamp


async def test_the_sweep_gives_up_when_wikipedia_keeps_failing(uow: UowFactory) -> None:
    user = await person(uow)
    for n in range(5):
        made = await trip_cases.create_trip(uow(), user, draft(f"Place {n}"), now=NOW)
        stops = [Stop(f"Spot {n}", date(2026, 11, 10), date(2026, 11, 12))]
        await trip_cases.set_stops(uow(), user, made.id, stops, now=NOW)
    locator = FakeLocator()
    locator.fail = True
    assert await places.sweep(uow, locator, now=NOW) == places.GIVE_UP_AFTER
    assert len(locator.asked) == places.GIVE_UP_AFTER


async def test_names_that_always_fail_cant_hold_up_a_good_one(uow: UowFactory) -> None:
    user = await person(uow)
    locator = FakeLocator()
    locator.broken = {"Bad 0", "Bad 1", "Bad 2"}
    # Three trips with a name that always errors, soonest first, then one that's fine.
    for n in range(3):
        bad = trip_cases.TripDraft(
            destination=f"Place {n}",
            start=date(2026, 11, 1 + n),
            end=date(2026, 11, 20),
            currency="JPY",
        )
        made = await trip_cases.create_trip(uow(), user, bad, now=NOW)
        stops = [Stop(f"Bad {n}", date(2026, 11, 1 + n), date(2026, 11, 5 + n))]
        await trip_cases.set_stops(uow(), user, made.id, stops, now=NOW)
    good = await trip_cases.create_trip(uow(), user, draft(), now=NOW)
    await trip_cases.set_stops(uow(), user, good.id, route()[:1], now=NOW)

    # The first sweep meets the three failures and gives up; the next goes straight to the good one.
    assert await places.sweep(uow, locator, now=NOW) == places.GIVE_UP_AFTER
    assert (await stops_of(uow, user.id, good.id))[0].lat is None
    assert await places.sweep(uow, locator, now=NOW) == 1
    assert (await stops_of(uow, user.id, good.id))[0].lat == KNOWN["kyoto"][0]

    # The failing names wait: a day, then two, four and seven, and never longer.
    assert await places.sweep(uow, locator, now=NOW) == 0
    for days in (1, 3, 7, 14, 21):
        assert await places.sweep(uow, locator, now=NOW + timedelta(days=days - 1)) == 0, days
        assert await places.sweep(uow, locator, now=NOW + timedelta(days=days)) == 3, days
