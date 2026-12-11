"""Live travel times for the itinerary feasibility check, from the app's ``Routes`` service."""

import logging

from nexus.domain.ledger import UserId
from nexus.domain.places import place_id
from nexus.domain.routes import Mode
from nexus.unreleased.stage.builders import RoutesLike
from nexus.unreleased.stage.feasibility import LegTime, TransitMode
from nexus.unreleased.stage.schemas import ItinerarySlot

log = logging.getLogger(__name__)

_MODES: dict[TransitMode, Mode] = {
    "walk": Mode.WALK,
    "transit": Mode.TRANSIT,
    "drive": Mode.DRIVE,
}


def routes_leg_time(routes: RoutesLike, user_id: UserId) -> LegTime:
    """A ``LegTime`` that asks Google's Routes API (through ``Routes``) between two stops.

    Routes works on Google place ids, so a hop where either stop has no ``place_id`` (the
    curated fixtures) is not asked and returns None; the feasibility check then falls back to
    its distance estimate. Never raises: any failure is a None as well.
    """

    async def leg_time(a: ItinerarySlot, b: ItinerarySlot, mode: TransitMode) -> int | None:
        origin, destination = place_id(a.place_id), place_id(b.place_id)
        if origin is None or destination is None:
            return None
        try:
            leg = await routes.leg(user_id, origin, destination, _MODES[mode])
        except Exception:
            log.info("stage leg time failed; using the estimate", exc_info=True)
            return None
        if leg is None or leg.seconds <= 0:
            return None
        return max(1, round(leg.seconds / 60))

    return leg_time
