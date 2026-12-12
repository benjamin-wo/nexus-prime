"""Saves a Stage itinerary as a real trip, through the app's existing trip code."""

import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta

from nexus.application.clock import utcnow
from nexus.application.ports import UnitOfWork
from nexus.application.trips import TripDraft, create_trip, local_today
from nexus.application.users import get_user
from nexus.domain.errors import NexusError
from nexus.domain.ledger import UserId
from nexus.domain.trips import MAX_NOTES
from nexus.unreleased.stage.plan_saver import save_plan_trip
from nexus.unreleased.stage.schemas import ItineraryDay, ItineraryTimelinePayload

_log = logging.getLogger(__name__)

type UowFactory = Callable[[], UnitOfWork]

DEFAULT_START = (3, 20)  # "late March": the demo's season, when the days carry no dates


class TripSaveError(Exception):
    """The draft could not be saved as a trip; the message is safe to show."""


def late_march(today: date) -> date:
    """The next March 20th that is not already past."""
    month, day = DEFAULT_START
    this_year = date(today.year, month, day)
    return this_year if today <= this_year else date(today.year + 1, month, day)


def trip_dates(days: list[ItineraryDay], today: date) -> tuple[date, date]:
    """The trip's first and last day: the itinerary's own dates, else the next late March."""
    count = max(1, len(days))
    dated = [date.fromisoformat(d.date) for d in days if d.date]
    if dated and len(dated) == len(days):
        return min(dated), max(dated)
    start = late_march(today)
    return start, start + timedelta(days=count - 1)


def itinerary_notes(title: str, itinerary: ItineraryTimelinePayload) -> str:
    """A plain-text, day-by-day copy of the itinerary for the trip's notes."""
    lines = [title]
    for day in itinerary.days:
        lines += ["", day.label]
        lines += [f"{slot.start} {slot.title}" for slot in day.slots]
    return "\n".join(lines)[:MAX_NOTES]


class UowTripSaver:
    """``TripSaver`` over ``create_trip``: the user is loaded from the database by id."""

    def __init__(self, uow_factory: UowFactory, *, clock: Callable[[], datetime] = utcnow) -> None:
        self._uow = uow_factory
        self._clock = clock

    async def save_draft(
        self, user_id: UserId, title: str, itinerary: ItineraryTimelinePayload
    ) -> str:
        if not itinerary.days:
            raise TripSaveError("There is nothing in this draft to save.")
        now = self._clock()
        try:
            user = await get_user(self._uow(), user_id)
            if itinerary.source_trip is not None:
                # Opened from the user's own trip: a new trip with its plans, never an update.
                made = await save_plan_trip(self._uow, user, title, itinerary, now=now)
                return made.destination
            start, end = trip_dates(itinerary.days, local_today(user, now))
            draft = TripDraft(
                destination=itinerary.city or "Kyoto",
                start=start,
                end=end,
                currency=user.home_currency,
                notes=itinerary_notes(title, itinerary),
            )
            trip = await create_trip(self._uow(), user, draft, now=now)
        except NexusError as exc:
            # Domain errors are written for the user ("keep at most 50 trips").
            raise TripSaveError(f"Couldn't save the draft: {exc}") from exc
        except Exception as exc:
            # Anything else may carry SQL or internals: log it, show a fixed line.
            _log.exception("stage trip save failed")
            raise TripSaveError("Couldn't save the draft. Please try again.") from exc
        return trip.destination
