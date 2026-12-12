"""A made-up trip with its itinerary entries, and in-memory stand-ins for the trips source and the
unit of work, for the Stage tests that open a real trip. Every name and time here is invented."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import TracebackType
from typing import Any, Self
from uuid import UUID, uuid4

from nexus.domain.bookings import Booking, BookingDraft
from nexus.domain.errors import NotFound
from nexus.domain.ledger import UserId
from nexus.domain.trips import Trip
from nexus.unreleased.stage.schemas import ItineraryTimelinePayload
from nexus.unreleased.stage.trip_itinerary import itinerary_from_trip
from nexus.unreleased.stage.trips_source import TripListing

from .stage_fakes import USER

MADE = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
START, END = date(2027, 3, 12), date(2027, 3, 14)


def make_trip(
    destination: str = "Busan, Korea",
    start: date = START,
    end: date = END,
    *,
    labels: dict[date, str] | None = None,
    user: UserId = USER,
) -> Trip:
    return Trip(
        id=uuid4(),
        user_id=user,
        destination=destination,
        start=start,
        end=end,
        currency="KRW",
        budget=None,
        companions=(),
        set_aside=None,
        planned={},
        created_at=MADE,
        updated_at=MADE,
        notes="Bring the good camera",
        day_labels=labels or {},
    )


def _booking(trip: Trip, data: dict[str, Any], made: int) -> Booking:
    draft = BookingDraft.from_dict(data)
    assert draft is not None, data
    return Booking(
        uuid4(), trip.user_id, trip.id, None, draft, None, None, MADE + timedelta(minutes=made)
    )


def plan(
    trip: Trip,
    name: str,
    day: date | None,
    at: str | None = None,
    *,
    ends: str | None = None,
    category: str | None = None,
    place_id: str | None = None,
    order: int | None = None,
    made: int = 0,
) -> Booking:
    return _booking(
        trip,
        {
            "kind": "activity",
            "name": name,
            "day": day.isoformat() if day else None,
            "at": at,
            "ends_at": ends,
            "category": category,
            "place_id": place_id,
            "order": order,
        },
        made,
    )


def hotel(trip: Trip, name: str, check_in: date, check_out: date) -> Booking:
    return _booking(
        trip,
        {
            "kind": "hotel",
            "hotel": name,
            "check_in": check_in.isoformat(),
            "check_out": check_out.isoformat(),
        },
        0,
    )


def flight(trip: Trip, number: str, origin: str, to: str, departs: str, arrives: str) -> Booking:
    return _booking(
        trip,
        {
            "kind": "flight",
            "provider": "Acme Air",
            "segments": [
                {"number": number, "from": origin, "to": to, "departs": departs, "arrives": arrives}
            ],
        },
        0,
    )


def busan() -> tuple[Trip, list[Booking]]:
    """Day 1: Haeundae (10:00 to 11:30), Jagalchi lunch (12:30), an untimed Gamcheon walk and
    the hotel check-in. Day 2: two untimed plans. Day 3: nothing."""
    trip = make_trip(labels={START: "Arrival"})
    d1, d2 = START, START + timedelta(days=1)
    return trip, [
        hotel(trip, "Seaside Inn", d1, d2),
        plan(trip, "Haeundae Beach", d1, "10:00", ends="11:30", category="Nature", made=1),
        plan(
            trip,
            "Jagalchi Market lunch",
            d1,
            "12:30",
            category="Food",
            place_id="ChIJjagalchi1",
            made=2,
        ),
        plan(trip, "Gamcheon Culture Village", d1, None, made=3),
        plan(trip, "Taejongdae Park", d2, None, made=4),
        plan(trip, "BIFF Square snacks", d2, None, category="Food", made=5),
    ]


def busan_payload() -> ItineraryTimelinePayload:
    trip, bookings = busan()
    return itinerary_from_trip(trip, bookings)


class FakeTrips:
    """``TripsLike`` over trips held in memory; records every call."""

    def __init__(self, *trips: tuple[Trip, list[Booking]], today: date | None = None) -> None:
        self.trips = list(trips)
        self.calls: list[tuple[str, UserId]] = []
        self.today = today

    async def list_trips(self, user_id: UserId) -> list[TripListing]:
        self.calls.append(("list", user_id))
        ordered = sorted((t for t, _ in self.trips if t.user_id == user_id), key=lambda t: t.start)
        return [
            TripListing(str(i), t.id, t.destination, t.start, t.end)
            for i, t in enumerate(ordered, 1)
        ]

    async def itinerary(
        self, user_id: UserId, trip_id: UUID, *, today: date | None = None
    ) -> ItineraryTimelinePayload:
        self.calls.append(("itinerary", user_id))
        for trip, bookings in self.trips:
            if trip.id == trip_id and trip.user_id == user_id:
                return itinerary_from_trip(trip, bookings, active=today)
        raise NotFound("no trip with that id")


class FakeTripRepo:
    """The slice of the trip repository the trips use cases touch, in memory."""

    def __init__(self, trips: Sequence[Trip] = (), bookings: Sequence[Booking] = ()) -> None:
        self.trips = {t.id: t for t in trips}
        self.bookings = {b.id: b for b in bookings}
        self.writes: list[str] = []

    async def list_trips(self, user_id: UserId) -> list[Trip]:
        return [t for t in self.trips.values() if t.user_id == user_id]

    async def get_trip(self, user_id: UserId, trip_id: UUID) -> Trip | None:
        found = self.trips.get(trip_id)
        return found if found is not None and found.user_id == user_id else None

    async def insert_trip(self, trip: Trip, home_currency: str) -> None:
        self.writes.append(f"insert_trip {trip.id}")
        self.trips[trip.id] = trip

    async def list_bookings(
        self, user_id: UserId, *, trip_id: UUID | None = None, unattached: bool = False
    ) -> list[Booking]:
        return [
            b
            for b in self.bookings.values()
            if b.user_id == user_id
            and (not unattached or b.trip_id is None)
            and (trip_id is None or b.trip_id == trip_id)
        ]

    async def insert_booking(self, booking: Booking) -> bool:
        self.writes.append(f"insert_booking {booking.id}")
        self.bookings[booking.id] = booking
        return True

    async def delete_booking(self, user_id: UserId, booking_id: UUID) -> bool:
        self.writes.append(f"delete_booking {booking_id}")
        return self.bookings.pop(booking_id, None) is not None

    async def delete_trip(self, user_id: UserId, trip_id: UUID) -> bool:
        self.writes.append(f"delete_trip {trip_id}")
        for key, booking in list(self.bookings.items()):
            if booking.trip_id == trip_id:
                self.bookings[key] = replace(booking, trip_id=None)
        return self.trips.pop(trip_id, None) is not None

    async def update_trip(self, trip: Trip, home_currency: str) -> None:
        self.writes.append(f"update_trip {trip.id}")
        self.trips[trip.id] = trip

    async def set_booking(self, *args: Any, **kwargs: Any) -> None:
        self.writes.append("set_booking")


class _Jobs:
    async def enqueue(self, *args: Any, **kwargs: Any) -> None:
        return None


class FakeUow:
    """One unit of work over a shared ``FakeTripRepo``."""

    def __init__(self, repo: FakeTripRepo) -> None:
        self.trips = repo
        self.jobs = _Jobs()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        return None

    async def commit(self) -> None:
        return None
