"""The Travel department's API: trips, what's been spent on them, money set aside
and settling up. Nothing here books or buys anything.

Each part owns a router; their routes are joined here in an order that keeps every route
where it was, because FastAPI answers with the first route that matches.
"""

from fastapi import APIRouter

from nexus.channels.web.travel import (
    bookings,
    money,
    places,
    prep,
    research,
    sharing,
    trips,
)
from nexus.channels.web.travel.shapes import map_key
from nexus.channels.web.travel.shared import shared_router

# Each part carries the /api/travel prefix itself (see shapes.PREFIX), and its routes are
# copied in as they are, so the auth check in test_shared_trips can read every one.
router = APIRouter()
for part in (
    trips.router,
    money.router,
    bookings.router,
    research.router,
    places.router,
    prep.router,
    sharing.router,
):
    router.routes.extend(part.routes)

__all__ = ["map_key", "router", "shared_router"]
