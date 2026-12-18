"""A real trip as a ``travel.itinerary`` payload (ADR 0007, decision 6). Pure: no I/O.

Days come from the trip's dates (and its day labels); each day's slots are the trip's itinerary
entries in the order ``domain.itinerary`` shows them: plans, hotel check-ins, and the flights and
trains that leave or land that day. Nothing is invented: a slot is an entry, with the entry's
real time where it has one. A plan with no time takes the time the day has reached when its turn
comes (the feasibility check then reflows it; before the day's first timed entry, it is
fitted to end where that begins); a hotel check-in is at the usual 15:00.

Slot ids are derived from the entry ids (``b_<entry id>``; a flight or train that is on two days
gets ``b_<entry id>_<day>`` on each), so a slot always names the entry it came from. Places are
linked where the entry has one. Places to visit that are not on a day yet are not on the
timeline.
"""

import re
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta
from uuid import UUID

from nexus.domain import itinerary
from nexus.domain.bookings import Booking, BookingKind
from nexus.domain.trips import Trip
from nexus.unreleased.stage.schemas import (
    ItineraryDay,
    ItinerarySlot,
    ItineraryTimelinePayload,
    SlotKind,
)

SLOT_PREFIX = "b_"
MIN_SLOT, MAX_SLOT = 5, 600
CHECK_IN_MINUTES = 30
LANDING_MINUTES = 15
_END_OF_DAY = 23 * 60 + 59
_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_SLOT_ID = re.compile(rf"^{SLOT_PREFIX}({_UUID})")
_MEAL_WORDS = ("lunch", "dinner", "breakfast", "brunch")
_CAFE_WORDS = ("coffee", "cafe", "café", "espresso")
_BY_CATEGORY: dict[str, SlotKind] = {
    "food": "meal",
    "shopping": "shopping",
    "nature": "walk",
}


def slot_id(booking_id: UUID, day: date | None = None) -> str:
    """The slot id of an entry (with the day, for a flight or train shown on two days)."""
    base = f"{SLOT_PREFIX}{booking_id}"
    return f"{base}_{day.isoformat()}" if day is not None else base


def entry_of_slot(slot: str) -> UUID | None:
    """The itinerary entry a slot id was derived from; None for a slot added on the Stage."""
    found = _SLOT_ID.match(slot)
    return UUID(found.group(1)) if found else None


def _minutes(at: time) -> int:
    return at.hour * 60 + at.minute


def hhmm(minutes: int) -> str:
    clamped = max(0, min(_END_OF_DAY, minutes))
    return f"{clamped // 60:02d}:{clamped % 60:02d}"


def _length(minutes: int) -> int:
    return max(MIN_SLOT, min(MAX_SLOT, minutes))


def plan_kind(title: str, category: str | None) -> SlotKind:
    """A plan's slot kind from its title and category (Food, Sight, Shopping, ...)."""
    folded = title.casefold()
    if any(word in folded for word in _MEAL_WORDS):
        return "meal"
    if any(word in folded for word in _CAFE_WORDS):
        return "cafe"
    return _BY_CATEGORY.get((category or "").strip().casefold(), "sight")


class _Spec:
    """One entry's slot on one day, before its anchor ref and (maybe) its time are known."""

    def __init__(
        self,
        booking: Booking,
        day: date,
        title: str,
        kind: SlotKind,
        start: int | None,
        minutes: int,
        *,
        fixed: bool,
        sid: str,
    ) -> None:
        self.booking = booking
        self.day = day
        self.title = title
        self.kind = kind
        self.start = start
        self.minutes = minutes
        self.fixed = fixed
        self.sid = sid


def _spec(b: Booking, day: date) -> _Spec | None:
    d = b.draft
    if d.kind is BookingKind.ACTIVITY:
        minutes = itinerary.usual_minutes(d.category)
        if d.at is not None and d.ends_at is not None:
            minutes = _minutes(d.ends_at) - _minutes(d.at)
        return _Spec(
            b,
            day,
            d.title,
            plan_kind(d.title, d.category),
            _minutes(d.at) if d.at is not None else None,
            _length(minutes),
            fixed=d.at is not None,
            sid=slot_id(b.id),
        )
    if d.kind is BookingKind.HOTEL:
        name = d.hotel or d.provider or "Hotel"
        return _Spec(
            b,
            day,
            f"Check in: {name}",
            "stay",
            _minutes(itinerary.CHECK_IN),
            CHECK_IN_MINUTES,
            fixed=True,
            sid=slot_id(b.id),
        )
    kind: SlotKind = "flight" if d.kind is BookingKind.FLIGHT else "train"
    out = sorted(itinerary.leaving(b, day), key=lambda s: s.departs or datetime.min)
    if out and out[0].departs is not None:
        start = _minutes(out[0].departs.time())
        arrives = out[-1].arrives
        end = _minutes(arrives.time()) if arrives and arrives.date() == day else _END_OF_DAY
        return _Spec(
            b, day, d.title, kind, start, _length(end - start), fixed=True, sid=slot_id(b.id, day)
        )
    back = [s.arrives for s in itinerary.landing(b, day) if s.arrives is not None]
    if not back:
        return None
    return _Spec(
        b,
        day,
        f"Arrive: {d.title}",
        kind,
        _minutes(max(back).time()),
        LANDING_MINUTES,
        fixed=True,
        sid=slot_id(b.id, day),
    )


def _cursor_start(specs: list[_Spec]) -> int:
    """Where the day's leading untimed plans begin: at 09:00 when they fit before the first
    timed entry, else as late as lets them end where it starts (never before midnight)."""
    morning = _minutes(itinerary.DAY_STARTS)
    untimed = 0
    for spec in specs:
        if spec.start is not None:
            return min(morning, max(0, spec.start - untimed))
        untimed += spec.minutes
    return morning


def _slots(bookings: Sequence[Booking], day: date) -> list[ItinerarySlot]:
    specs = [s for b in itinerary.on_day(bookings, day) if (s := _spec(b, day)) is not None]
    slots: list[ItinerarySlot] = []
    cursor = _cursor_start(specs)
    for spec in specs:
        start = spec.start if spec.start is not None else cursor
        d = spec.booking.draft
        slots.append(
            ItinerarySlot(
                slot_id=spec.sid,
                anchor_ref=f"#{len(slots) + 1}",
                start=hhmm(start),
                duration_min=spec.minutes,
                title=spec.title,
                kind=spec.kind,
                place_id=d.place_id,
                lat=d.lat,
                lng=d.lng,
                fixed_start=spec.fixed,
            )
        )
        cursor = min(_END_OF_DAY, start + spec.minutes)
    return slots


def trip_days(trip: Trip, bookings: Sequence[Booking]) -> list[date]:
    """Every day of the trip, plus any day outside it that an entry is on (an overnight
    flight out the day before), in order."""
    own = [trip.start + timedelta(days=n) for n in range(trip.days)]
    extra = [d for d in itinerary.days_of(bookings) if d < trip.start or d > trip.end]
    return sorted({*own, *extra})


def _label(trip: Trip, day: date) -> tuple[str, str]:
    """(key, label) of a day: "day_3" and "Day 3 · Busan", or for a day outside the trip its
    date."""
    named = trip.day_labels.get(day)
    if trip.start <= day <= trip.end:
        number = (day - trip.start).days + 1
        return f"day_{number}", f"Day {number} · {named}" if named else f"Day {number}"
    return f"extra_{day:%Y%m%d}", f"{day:%a %d %b} · {named}" if named else f"{day:%a %d %b}"


def itinerary_from_trip(
    trip: Trip, bookings: Sequence[Booking], *, active: date | None = None
) -> ItineraryTimelinePayload:
    """The trip as an itinerary timeline: every day, its entries as slots, no checks run yet.

    ``active`` is the day to open on (default: the trip's first).
    """
    days: list[ItineraryDay] = []
    for day in trip_days(trip, bookings):
        key, label = _label(trip, day)
        days.append(
            ItineraryDay(key=key, label=label, date=day.isoformat(), slots=_slots(bookings, day))
        )
    opened = next((d.key for d in days if active and d.date == active.isoformat()), days[0].key)
    return ItineraryTimelinePayload(
        city=trip.destination, days=days, active_day=opened, source_trip=str(trip.id)
    )
