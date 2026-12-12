"""Made-up trips for the Stage evals: a four-day Lisbon trip and a short Porto one, and an
in-memory trips source over them. Every name, day and time here is invented."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from nexus.domain.bookings import Booking, BookingDraft
from nexus.domain.errors import NotFound
from nexus.domain.ledger import UserId
from nexus.domain.trips import Trip
from nexus.unreleased.stage.schemas import ItineraryTimelinePayload
from nexus.unreleased.stage.trip_itinerary import itinerary_from_trip
from nexus.unreleased.stage.trips_source import TripListing

USER = UserId(UUID("00000000-0000-0000-0000-0000000000e1"))
MADE = datetime(2026, 11, 1, 9, 0, tzinfo=UTC)
LISBON_START = date(2027, 5, 10)


def _trip(destination: str, start: date, end: date, labels: dict[date, str]) -> Trip:
    return Trip(
        id=uuid4(),
        user_id=USER,
        destination=destination,
        start=start,
        end=end,
        currency="EUR",
        budget=None,
        companions=(),
        set_aside=None,
        planned={},
        created_at=MADE,
        updated_at=MADE,
        notes=None,
        day_labels=labels,
    )


class _Plans:
    """Entries of one trip, made in order (``order`` keeps each day's sequence as written)."""

    def __init__(self, trip: Trip) -> None:
        self.trip = trip
        self.bookings: list[Booking] = []
        self._made = 0

    def _add(self, data: dict[str, Any]) -> None:
        self._made += 1
        draft = BookingDraft.from_dict(data)
        if draft is None:
            raise ValueError(f"not a booking: {data}")
        self.bookings.append(
            Booking(
                uuid4(),
                self.trip.user_id,
                self.trip.id,
                None,
                draft,
                None,
                None,
                MADE + timedelta(minutes=self._made),
            )
        )

    def plan(
        self,
        day: int,
        name: str,
        at: str | None = None,
        *,
        ends: str | None = None,
        category: str | None = None,
    ) -> None:
        when = self.trip.start + timedelta(days=day - 1)
        self._add(
            {
                "kind": "activity",
                "name": name,
                "day": when.isoformat(),
                "at": at,
                "ends_at": ends,
                "category": category,
                "order": self._made + 1,
            }
        )

    def hotel(self, name: str, first_day: int, last_day: int) -> None:
        start = self.trip.start
        self._add(
            {
                "kind": "hotel",
                "hotel": name,
                "check_in": (start + timedelta(days=first_day - 1)).isoformat(),
                "check_out": (start + timedelta(days=last_day)).isoformat(),
            }
        )


def lisbon() -> tuple[Trip, list[Booking]]:
    """Four days. Day 1: six stops with a fixed lunch and the hotel check-in. Day 2: a day
    trip. Day 3: a lunch that overlaps the aquarium (so a suggested fix). Day 4: four stops."""
    trip = _trip("Lisbon, Portugal", LISBON_START, LISBON_START + timedelta(days=3), {})
    p = _Plans(trip)
    p.plan(1, "Coffee at A Brasileira", "09:00", category="Food")
    p.plan(1, "Belem Tower")
    p.plan(1, "Jeronimos Monastery")
    p.plan(1, "Lunch at Time Out Market", "12:30", category="Food")
    p.plan(1, "Alfama walk", category="Nature")
    p.plan(1, "Sunset at Miradouro da Graca")
    p.hotel("Casa Alfama", 1, 4)
    p.plan(2, "Pena Palace", "10:00")
    p.plan(2, "Quinta da Regaleira")
    p.plan(2, "Lunch in Sintra", "13:00", category="Food")
    p.plan(2, "Moorish Castle")
    p.plan(2, "Coffee at Piriquita", category="Food")
    p.plan(3, "Lisbon Oceanarium", "10:00", ends="12:30")
    p.plan(3, "Lunch at Cervejaria Ramiro", "12:00", category="Food")
    p.plan(3, "Gulbenkian Museum")
    p.plan(3, "Shopping on Rua Augusta", category="Shopping")
    p.plan(4, "Tile Museum")
    p.plan(4, "Coffee at Pasteis de Nata", category="Food")
    p.plan(4, "LX Factory", category="Shopping")
    p.plan(4, "Farewell dinner at Taberna", "19:30", category="Food")
    return trip, p.bookings


def porto() -> tuple[Trip, list[Booking]]:
    trip = _trip("Porto, Portugal", date(2027, 9, 3), date(2027, 9, 4), {})
    p = _Plans(trip)
    p.plan(1, "Livraria Lello")
    p.plan(1, "Ribeira walk", category="Nature")
    p.plan(2, "Port cellar tasting", "15:00")
    return trip, p.bookings


class MadeUpTrips:
    """``TripsLike`` over trips held in memory."""

    def __init__(self, *trips: tuple[Trip, list[Booking]]) -> None:
        self.trips = list(trips)

    async def list_trips(self, user_id: UserId) -> list[TripListing]:
        ordered = sorted((t for t, _ in self.trips if t.user_id == user_id), key=lambda t: t.start)
        return [
            TripListing(str(n), t.id, t.destination, t.start, t.end)
            for n, t in enumerate(ordered, 1)
        ]

    async def itinerary(
        self, user_id: UserId, trip_id: UUID, *, today: date | None = None
    ) -> ItineraryTimelinePayload:
        for trip, bookings in self.trips:
            if trip.id == trip_id and trip.user_id == user_id:
                return itinerary_from_trip(trip, bookings, active=today)
        raise NotFound("no trip with that id")
