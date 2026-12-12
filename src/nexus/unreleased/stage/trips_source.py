"""The signed-in user's real trips as a source for the Stage (ADR 0007, decision 6).

``TripsLike`` is the port the Stage's tools and fast paths use; ``UowTripSource`` is the adapter
over the app's existing trips use cases and its unit of work. Every call takes the user id the
socket was authenticated as and reads only that user's trips (row-level security underneath).

The model never sees a trip id: ``TripListing.ref`` is the spoken handle ("1", the order the
trips are listed in) and ``destination`` the name.
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Protocol
from uuid import UUID

from nexus.application import trips as trip_cases
from nexus.application.ports import UnitOfWork
from nexus.domain.ledger import UserId, same_person
from nexus.unreleased.stage.ops import parse_ref
from nexus.unreleased.stage.schemas import ItineraryTimelinePayload
from nexus.unreleased.stage.trip_itinerary import itinerary_from_trip

type UowFactory = Callable[[], UnitOfWork]

_NEXT_WORDS = {"next", "upcoming", "current", "this", "latest", "coming"}
_FILLER_RE = re.compile(r"\b(?:my|the|trip|itinerary|number|no|#)\b|[#.]", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class TripListing:
    """One of the user's trips, as the Stage lists it."""

    ref: str  # "1", "2": its place in the list the user was told
    trip_id: UUID  # server side only
    destination: str
    start: date
    end: date

    def when(self) -> str:
        return f"{self.start:%-d %b %Y} to {self.end:%-d %b %Y}"


class TripsLike(Protocol):
    async def list_trips(self, user_id: UserId) -> list[TripListing]:
        """The user's trips, earliest first; empty when there are none."""
        ...

    async def itinerary(
        self, user_id: UserId, trip_id: UUID, *, today: date | None = None
    ) -> ItineraryTimelinePayload:
        """The trip as an itinerary timeline. ``NotFound`` when it is not the user's."""
        ...


class UowTripSource:
    """``TripsLike`` over the trips use cases, each call in its own unit of work."""

    def __init__(self, uow_factory: UowFactory) -> None:
        self._uow = uow_factory

    async def list_trips(self, user_id: UserId) -> list[TripListing]:
        trips = sorted(await trip_cases.list_trips(self._uow(), user_id), key=lambda t: t.start)
        return [
            TripListing(str(n), t.id, t.destination, t.start, t.end)
            for n, t in enumerate(trips, start=1)
        ]

    async def itinerary(
        self, user_id: UserId, trip_id: UUID, *, today: date | None = None
    ) -> ItineraryTimelinePayload:
        trip = await trip_cases.get_trip(self._uow(), user_id, trip_id)
        async with self._uow() as tx:
            bookings = await tx.trips.list_bookings(user_id, trip_id=trip_id)
        return itinerary_from_trip(trip, bookings, active=today)


def current_or_next(trips: Sequence[TripListing], today: date) -> TripListing | None:
    """The trip that is on, else the next one, else the one that ended last."""
    ongoing = [t for t in trips if t.start <= today <= t.end]
    if ongoing:
        return min(ongoing, key=lambda t: t.start)
    upcoming = [t for t in trips if t.start > today]
    if upcoming:
        return min(upcoming, key=lambda t: t.start)
    return max(trips, key=lambda t: t.end) if trips else None


def pick_trip(trips: Sequence[TripListing], query: str, today: date) -> TripListing | None:
    """The trip a spoken name or number points at: "Tokyo", "japan", "2", "the first one",
    "next". None when nothing matches. With several matches, the one that is on or next."""
    if not trips:
        return None
    text = query.strip().casefold()
    if not text or _NEXT_WORDS.issuperset(text.split()):
        return current_or_next(trips, today)
    number = parse_ref(_FILLER_RE.sub(" ", text).strip())
    if number is not None and 1 <= number <= len(trips):
        return trips[number - 1]
    name = " ".join(_FILLER_RE.sub(" ", text).split()) or text
    matches = [
        t
        for t in trips
        if name in t.destination.casefold()
        or t.destination.casefold() in name
        or same_person(t.destination, name)
    ]
    return current_or_next(matches, today) if matches else None


def say_trips(trips: Sequence[TripListing]) -> str:
    """The spoken list: names only, and how to open one."""
    names = [t.destination for t in trips]
    if len(names) == 1:
        return f"You have one trip, {names[0]}. Say open my {names[0]} trip."
    return (
        f"You have {len(names)} trips: {', '.join(names[:-1])} and {names[-1]}. Say which to open."
    )
