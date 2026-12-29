"""Web API: the user's own settings for space suggestions (ADR 0009, plan Phase 4.2).

Prime may offer to file a message in one of the user's spaces, ask a short question when it is
not clear, or offer a new one (``agent.space_suggest_service``). These routes are the Settings row
for it. Like the spaces routes they answer 404 unless ``SPACES_ENABLED`` is on and the user has the
``spaces`` feature.

- ``GET /spaces/suggestions``: ``{enabled, blocked, shown}``; ``blocked`` counts the spaces and
  subjects they said "Don't suggest this" or "Not now" to; ``shown`` is false while suggestions
  are only recorded (``SHOW_SUGGESTIONS``), and the app then leaves the row out.
- ``PATCH /spaces/suggestions`` ``{enabled}``: the on/off switch. Off, nothing is suggested and
  no model is asked.
- ``DELETE /spaces/suggestions``: "Reset what I said no to". The switch stays as it is.

This router is mounted before ``spaces_api.router``, whose ``/spaces/{id}`` would otherwise take
``suggestions`` for an id.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from nexus.agent.space_suggestions import SHOW_SUGGESTIONS
from nexus.application import space_suggestions as cases
from nexus.application.features import SPACES, feature_on
from nexus.channels.web.security import Auth, Authed, Runtime
from nexus.channels.web.shapes import Model


async def _switched_on(web: Runtime) -> None:
    if not web.settings.spaces_enabled:
        raise HTTPException(status_code=404)


router = APIRouter(prefix="/api", dependencies=[Depends(_switched_on)])


async def _own_switch(auth: Auth, web: Runtime) -> Authed:
    if not await feature_on(web.uow(), web.settings.spaces_enabled, auth.user.id, SPACES):
        raise HTTPException(status_code=404)
    return auth


Spaces = Annotated[Authed, Depends(_own_switch)]


class SuggestionsOut(Model):
    enabled: bool
    blocked: int
    shown: bool


class SuggestionsIn(Model):
    enabled: bool


def _out(found: cases.Switch) -> SuggestionsOut:
    return SuggestionsOut(enabled=found.enabled, blocked=found.blocked, shown=SHOW_SUGGESTIONS)


@router.get("/spaces/suggestions")
async def get_suggestions(auth: Spaces, web: Runtime) -> SuggestionsOut:
    return _out(await cases.settings(web.uow, auth.user, now=web.clock()))


@router.patch("/spaces/suggestions")
async def set_suggestions(body: SuggestionsIn, auth: Spaces, web: Runtime) -> SuggestionsOut:
    return _out(await cases.set_enabled(web.uow, auth.user, body.enabled, now=web.clock()))


@router.delete("/spaces/suggestions")
async def reset_suggestions(auth: Spaces, web: Runtime) -> SuggestionsOut:
    return _out(await cases.reset(web.uow, auth.user, now=web.clock()))
