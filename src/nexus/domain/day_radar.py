"""Decisions from one private itinerary day and optional public daily evidence."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from itertools import pairwise

from nexus.domain import itinerary
from nexus.domain.bookings import Booking, BookingKind
from nexus.domain.trips import DayWatch
from nexus.domain.weather import describe

HORIZON = timedelta(days=2)
SEVERE = {56, 57, 65, 66, 67, 75, 82, 86, 95, 96, 99}


@dataclass(frozen=True, slots=True)
class Forecast:
    place: str
    checked: datetime
    rain: int | None
    code: int | None


@dataclass(frozen=True, slots=True)
class Signal:
    priority: int
    kind: str
    text: str


def _connection(bookings: list[Booking], day: date, earliest: time) -> Signal | None:
    """Only compare adjacent legs at the same named station or airport in one booking."""
    for booking in bookings:
        draft = booking.draft
        if draft.kind not in (BookingKind.FLIGHT, BookingKind.RAIL):
            continue
        for a, b in pairwise(draft.segments):
            if not a.destination or not b.origin or a.destination.casefold() != b.origin.casefold():
                continue
            if (
                a.arrives is None
                or b.departs is None
                or b.departs.date() != day
                or b.departs.time() < earliest
            ):
                continue
            gap = (b.departs - a.arrives).total_seconds() / 60
            if gap < 0:
                return Signal(
                    0,
                    "travel_watch",
                    f"The connection at {b.origin} leaves before you arrive. Check the booking.",
                )
            if gap < (60 if draft.kind == BookingKind.FLIGHT else 15):
                return Signal(
                    0,
                    "travel_watch",
                    f"Only {int(gap)} min to change at {b.origin}. Check the transfer.",
                )
    return None


def decide(
    watch: DayWatch, bookings: list[Booking], forecast: Forecast | None, local: datetime
) -> Signal | None:
    """Use itinerary wall times. No inference about actual delays or who is traveling."""
    day = watch.day
    if not local.date() <= day <= local.date() + HORIZON:
        return None
    after = local.time() if day == local.date() else time.min
    arranged = itinerary.on_day(bookings, day)
    if transfer := _connection(arranged, day, after):
        return transfer
    travel = any(
        t and t.date() == day and t.time() >= after
        for booking in arranged
        if booking.draft.kind in (BookingKind.FLIGHT, BookingKind.RAIL)
        for leg in booking.draft.segments
        for t in (leg.departs, leg.arrives)
    )
    if forecast and forecast.code in SEVERE:
        action = (
            "Check service with your carrier before leaving."
            if travel
            else "Consider moving the outing indoors."
        )
        return Signal(
            0 if travel else 2,
            "travel_watch" if travel else "weather_watch",
            f"{describe(forecast.code)} forecast in {forecast.place}. {action}",
        )
    if watch.start and watch.end and watch.end > after:
        for booking in arranged:
            window = itinerary.occupied(booking, day)
            if window and max(after, watch.start, window[0]) < min(watch.end, window[1]):
                title = booking.draft.title
                return Signal(
                    1,
                    "family_watch",
                    f"{title} overlaps family time ({watch.start:%H:%M} to {watch.end:%H:%M}).",
                )
    if forecast and forecast.rain is not None and 60 <= forecast.rain <= 100:
        return Signal(
            3,
            "weather_watch",
            f"{forecast.rain}% chance of rain in {forecast.place}. Keep an indoor option handy.",
        )
    return None
