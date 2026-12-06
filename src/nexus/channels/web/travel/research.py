"""Research runs turned into trips and ideas."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from nexus.application import travel_research as research_cases
from nexus.channels.web.security import Auth, Runtime
from nexus.channels.web.travel.shapes import PREFIX, Model, TripOut, _open, _today, _trip, _uuid

router = APIRouter(prefix=PREFIX)


# --- research ---------------------------------------------------------------------------


@router.get("/research/{run_id}")
async def get_research(run_id: str, auth: Auth, web: Runtime) -> dict[str, Any]:
    """A finished trip research: when to go, costs with sources, areas, the budget."""
    found = await research_cases.research_result(web.uow(), auth.user, _uuid(run_id, "research"))
    return found.model_dump(mode="json")


@router.post("/research/{run_id}/trip", status_code=201)
async def research_to_trip(run_id: str, auth: Auth, web: Runtime) -> TripOut:
    trip = await research_cases.make_trip(
        web.uow, auth.user, _uuid(run_id, "research"), now=web.clock()
    )
    return _trip(trip, _today(auth, web))


class ResearchIdeasIn(Model):
    trip_id: UUID
    # Names of the research's areas ("Shinjuku"); each one's things to do become ideas.
    areas: list[str] = Field(min_length=1, max_length=research_cases.MAX_IDEA_AREAS)


class ResearchIdeasOut(Model):
    added: int  # ideas saved on the trip, each under a list named after its area
    skipped: int  # already on the trip
    stop_suggestion: str | None  # the research's place when it isn't any of the trip's stops


@router.post("/research/{run_id}/ideas")
async def research_ideas(
    run_id: str, body: ResearchIdeasIn, auth: Auth, web: Runtime
) -> ResearchIdeasOut:
    """Saves the chosen research areas' things to do as ideas (places to visit) on one
    of the user's upcoming or ongoing trips. 404 for a research or trip that isn't theirs,
    422 for a finished trip, an unknown area or a full trip. Safe to repeat: what's already
    there is skipped."""
    await _open(web, auth, str(body.trip_id), owner_only=True)
    found = await research_cases.ideas_from_areas(
        web.uow,
        web.places,
        auth.user,
        _uuid(run_id, "research"),
        body.trip_id,
        body.areas,
        now=web.clock(),
    )
    return ResearchIdeasOut(
        added=found.added, skipped=found.skipped, stop_suggestion=found.stop_suggestion
    )
