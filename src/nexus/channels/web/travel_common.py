"""Request parsing and shared authorization gates for trip routes."""

from datetime import date
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from nexus.application import trip_access as access_cases
from nexus.application import trips as trip_cases
from nexus.channels.web.security import Auth, Runtime, TripAuth, WebRuntime
from nexus.domain.errors import NotFound


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _uuid(value: str, what: str = "trip") -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise NotFound(f"no {what} with that id") from exc


def _today(auth: Auth | TripAuth, web: Runtime) -> date:
    return trip_cases.local_today(auth.user, web.clock())


# Who may do what on a trip is decided by ``_open`` and ``_open_booking`` before anything
# else happens. They answer with the trip's owner, and the use cases then run as that
# owner (``opened.owner``, ``opened.access.owner_id``), never as the person asking: a
# member's edit is the owner's trip being edited. A person with no part in the trip gets
# the same 404 as for a trip that doesn't exist.


async def _open(
    web: WebRuntime, auth: Auth | TripAuth, trip_id: str, *, owner_only: bool = False
) -> access_cases.Opened:
    return await access_cases.open_trip(web.uow(), auth.user, _uuid(trip_id), owner_only=owner_only)


async def _open_booking(
    web: WebRuntime, auth: Auth | TripAuth, booking_id: str, *, owner_only: bool = False
) -> access_cases.Opened:
    return await access_cases.open_booking(
        web.uow(), auth.user, _uuid(booking_id, "booking"), owner_only=owner_only
    )
