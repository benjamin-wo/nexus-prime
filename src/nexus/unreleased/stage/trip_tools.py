"""Opening the user's own trips on the Stage: ``open_trip_itinerary`` and "show my trips".

Both the model's tool and the no-model fast paths run through here. The trip is found by name or
number among the signed-in user's own trips, built into a ``travel.itinerary`` screen by
``trip_itinerary`` and checked for feasibility like any itinerary. The model gets names and
spoken refs ("1", "Tokyo"), never ids; a name that matches nothing comes back as an error that
lists the trips, so the model can correct itself.
"""

import logging
from datetime import date
from typing import Any

from nexus.agent.stage_views import kind_for_template
from nexus.domain.errors import NotFound
from nexus.domain.ledger import UserId
from nexus.unreleased.stage.actions import open_day_anchors
from nexus.unreleased.stage.feasibility import LegTime, check_trip
from nexus.unreleased.stage.ops import StageOps, new_screen
from nexus.unreleased.stage.trips_source import TripListing, TripsLike, pick_trip, say_trips

log = logging.getLogger(__name__)

type Result = dict[str, Any]

NO_TRIPS = "You don't have any trips yet. Say plan a trip to Kyoto to start a new one."
NO_TRIP_SOURCE = "I can't reach your trips right now."


def _rows(trips: list[TripListing]) -> list[dict[str, str]]:
    return [{"ref": t.ref, "name": t.destination, "dates": t.when()} for t in trips]


async def list_trips(trips: TripsLike | None, user_id: UserId) -> Result:
    """The user's trips by name, for "show my trips"."""
    if trips is None:
        return {"error": "trips are not connected", "spoken": NO_TRIP_SOURCE}
    found = await trips.list_trips(user_id)
    if not found:
        return {"trips": [], "spoken": NO_TRIPS}
    return {"trips": _rows(found), "spoken": say_trips(found)}


async def open_trip(
    ops: StageOps, trips: TripsLike | None, leg_time: LegTime | None, today: date, query: str
) -> Result:
    """Open the user's trip ``query`` (a name, a number, "next") as an itinerary screen."""
    if trips is None:
        return {"error": "trips are not connected", "spoken": NO_TRIP_SOURCE}
    listing = await trips.list_trips(ops.user_id)
    if not listing:
        return {"trips": [], "spoken": NO_TRIPS}
    found = pick_trip(listing, query, today)
    if found is None:
        names = ", ".join(f"{t.ref} {t.destination}" for t in listing)
        return {
            "error": f"no trip matches {query!r}; trips: {names}",
            "trips": _rows(listing),
            "spoken": f"I don't see a trip to {query}. You have "
            + ", ".join(t.destination for t in listing)
            + ".",
        }
    try:
        built = await trips.itinerary(ops.user_id, found.trip_id, today=today)
    except NotFound:
        return {"error": "that trip is no longer available", "spoken": NO_TRIP_SOURCE}
    checked = await check_trip(built, leg_time)
    payload = checked.model_dump(mode="json")
    stops = sum(len(d.slots) for d in checked.days)
    unit = "day" if len(checked.days) == 1 else "days"
    screen = new_screen(
        "itinerary_timeline",
        f"{found.destination} · {len(checked.days)} {unit}",
        f"{found.destination} · {stops} stops",
        "Itinerary",
        open_day_anchors([], payload),
        payload,
        kind=kind_for_template("itinerary_timeline"),
    )
    await ops.push(screen)
    open_day = next(d for d in checked.days if d.key == checked.active_day)
    spoken = (
        f"Here's {found.destination}: {len(checked.days)} {unit}, {stops} stops."
        if stops
        else f"Here's {found.destination}: {len(checked.days)} {unit}, nothing planned yet."
    )
    if checked.issues:
        spoken += f" Heads up: {checked.issues[0].message}."
    return {
        "shown": "itinerary",
        "trip": found.destination,
        "days": len(checked.days),
        "stops": stops,
        "open_day": [
            {"ref": s.anchor_ref, "start": s.start, "title": s.title} for s in open_day.slots
        ],
        "issues": [{"kind": i.kind, "message": i.message} for i in checked.issues],
        "spoken": spoken,
    }
