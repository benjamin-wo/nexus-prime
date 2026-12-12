"""Saving a Stage itinerary that was opened from a real trip: always a NEW trip.

The new trip takes the original's dates and currency and is named by the confirm sheet's title
("Tokyo (Stage plan)"). Its plans are recreated one by one through the same use case the Trips
page uses for a hand-made entry (``bookings.add_manual``), in the order and at the times the
screen shows. The original trip and its entries are only read, never written: not updated, not
moved, not deleted.

Flights, trains and hotel stays are the user's real reservations, so they are not copied: a copy
would send their check-in and arrival reminders twice. They stay on the original trip. A cost is
money, which the Stage never touches, so no cost is copied either.
"""

import logging
from collections.abc import Callable
from datetime import datetime, time, timedelta
from uuid import UUID

from nexus.application import bookings as booking_cases
from nexus.application import trips as trip_cases
from nexus.application.ports import UnitOfWork
from nexus.domain.bookings import Booking, BookingKind
from nexus.domain.ledger import User
from nexus.domain.trips import Trip
from nexus.unreleased.stage.schemas import ItineraryDay, ItinerarySlot, ItineraryTimelinePayload
from nexus.unreleased.stage.trip_itinerary import entry_of_slot

log = logging.getLogger(__name__)

type UowFactory = Callable[[], UnitOfWork]

_KIND_CATEGORY = {
    "sight": "Sight",
    "meal": "Food",
    "cafe": "Food",
    "shopping": "Shopping",
    "walk": "Nature",
}
_PLAN_KINDS = ("sight", "meal", "cafe", "reset", "walk", "shopping")


def _clock(text: str) -> time:
    return time.fromisoformat(text)


def _ends(start: str, minutes: int) -> str | None:
    """When a slot that starts at ``start`` and lasts ``minutes`` is over; None past midnight."""
    end = datetime.combine(datetime.min, _clock(start)) + timedelta(minutes=minutes)
    return f"{end:%H:%M}" if end.date() == datetime.min.date() else None


def _timed(slot: ItinerarySlot, plan: Booking | None) -> bool:
    """Whether the saved plan has a time: it had one, or the user pinned one on the screen."""
    return slot.fixed_start or (plan is not None and plan.draft.at is not None)


def _plan_details(
    day: ItineraryDay, slot: ItinerarySlot, order: int, plan: Booking | None
) -> dict[str, object] | None:
    """What to add for one slot of a day, or None when it is not a plan (a stay, a journey)."""
    if plan is not None and plan.draft.kind is not BookingKind.ACTIVITY:
        return None
    if plan is None and (entry_of_slot(slot.slot_id) is not None or slot.kind not in _PLAN_KINDS):
        return None  # a slot of an entry that is gone, or a stay or journey: not ours to make
    details: dict[str, object] = plan.draft.as_dict() if plan is not None else {"kind": "activity"}
    at = slot.start if _timed(slot, plan) else None
    details.update(day=day.date, order=order, at=at)
    if plan is None:
        details.update(name=slot.title, category=_KIND_CATEGORY.get(slot.kind))
    if at is None:
        details["ends_at"] = None
    elif plan is None or plan.draft.at is None or plan.draft.at.strftime("%H:%M") != at:
        details["ends_at"] = _ends(at, slot.duration_min)  # new, or moved by a fix
    return details


async def save_plan_trip(
    uow: UowFactory,
    user: User,
    title: str,
    itinerary: ItineraryTimelinePayload,
    *,
    now: datetime,
) -> Trip:
    """Make a new trip from the screen; ``itinerary.source_trip`` is only read."""
    if itinerary.source_trip is None:
        raise ValueError("this itinerary was not opened from a trip")
    source = await trip_cases.get_trip(uow(), user.id, UUID(itinerary.source_trip))
    async with uow() as tx:
        entries = {b.id: b for b in await tx.trips.list_bookings(user.id, trip_id=source.id)}
    draft = trip_cases.TripDraft(
        destination=title,
        start=source.start,
        end=source.end,
        currency=source.currency,
        notes=f"A Stage plan made from your {source.destination} trip.",
    )
    created = await trip_cases.create_trip(uow(), user, draft, now=now)
    made: list[UUID] = []
    try:
        for day in itinerary.days:
            if day.date is None:
                continue
            order = 0
            for slot in day.slots:
                origin = entry_of_slot(slot.slot_id)
                details = _plan_details(day, slot, order, entries.get(origin) if origin else None)
                if details is None:
                    continue
                added = await booking_cases.add_manual(
                    uow(), user.id, created.id, details, None, now=now
                )
                made.append(added.id)
                order += 1
    except Exception:
        # Half a plan is worse than none: take back the trip this save made (only this one).
        log.warning("stage plan save failed; removing the new trip", exc_info=True)
        for entry_id in made:  # deleting a trip leaves its entries behind, so they go first
            await booking_cases.delete_booking(uow(), user.id, entry_id)
        await trip_cases.delete_trip(uow(), user.id, created.id)
        raise
    return created
