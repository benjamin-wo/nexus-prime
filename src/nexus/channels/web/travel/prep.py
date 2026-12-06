"""Cover photo, packing, currency, weather, and the Prep tab: to-dos, cover and documents."""

import logging
from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from nexus.application import destination_photos as photo_cases
from nexus.application import prep as prep_cases
from nexus.application import trip_access as access_cases
from nexus.application import trips as trip_cases
from nexus.application.weather import WeatherError
from nexus.channels.web.security import Auth, Runtime, TripAuth, WebRuntime
from nexus.channels.web.travel.shapes import (
    PREFIX,
    CoverOut,
    Model,
    PrepOut,
    TripOut,
    _cover,
    _note,
    _open,
    _suggestion,
    _today,
    _todo,
    _trip,
    _uuid,
)
from nexus.domain.currencies import currency_of
from nexus.domain.errors import Forbidden
from nexus.domain.ledger import User
from nexus.domain.money import Money
from nexus.domain.packing import MAX_ITEM, MAX_ITEMS, PackItem
from nexus.domain.prep import (
    MAX_COVER_NAME,
    MAX_COVER_NOTE,
    MAX_COVER_PHONE,
    MAX_COVER_REFERENCE,
    MAX_TODO,
    MAX_TODOS,
    CoverDraft,
    CoverKind,
    Todo,
)
from nexus.domain.trips import (
    Trip,
)
from nexus.domain.weather import YEARS, TripWeather, describe

log = logging.getLogger(__name__)

router = APIRouter(prefix=PREFIX)


# --- cover photo, packing list and weather ------------------------------------------------


async def _with_photo(
    web: WebRuntime,
    trip: Trip,
    today: date,
    *,
    member: bool = False,
    owner_name: str | None = None,
) -> TripOut:
    photos = await photo_cases.photos_of(web.uow(), [trip])
    return _trip(trip, today, photos, member=member, owner_name=owner_name)


class PhotoChoiceIn(Model):
    choice: trip_cases.PhotoChoice


@router.post("/trips/{trip_id}/photo")
async def choose_photo(trip_id: str, body: PhotoChoiceIn, auth: Auth, web: Runtime) -> TripOut:
    """Another photo of the place, no photo, or photos again."""
    await _open(web, auth, trip_id, owner_only=True)
    trip = await trip_cases.choose_photo(
        web.uow(), auth.user, _uuid(trip_id), body.choice, now=web.clock()
    )
    return await _with_photo(web, trip, _today(auth, web), owner_name=auth.user.display_name)


class PackItemIn(Model):
    text: str = Field(max_length=MAX_ITEM)
    done: bool = False


class PackingIn(Model):
    items: list[PackItemIn] = Field(max_length=MAX_ITEMS)


@router.put("/trips/{trip_id}/packing")
async def set_packing(trip_id: str, body: PackingIn, auth: TripAuth, web: Runtime) -> TripOut:
    """The whole packing list, ticks included."""
    opened = await _open(web, auth, trip_id)
    trip = await trip_cases.set_packing(
        web.uow(),
        opened.owner,
        _uuid(trip_id),
        [PackItem(i.text, i.done) for i in body.items],
        now=web.clock(),
    )
    await _note(web, opened, "changed the packing list")
    return await _with_photo(web, trip, _today(auth, web), **_viewer(opened))


def _viewer(opened: access_cases.Opened) -> dict[str, Any]:
    """What ``_with_photo`` needs to show a trip to the person who opened it."""
    return {"member": not opened.access.is_owner, "owner_name": opened.owner.display_name}


async def _weather(web: WebRuntime, trip: Trip, today: date) -> TripWeather | None:
    if web.weather is None:
        return None
    try:
        return await web.weather.for_trip(trip, today)
    except WeatherError:
        log.info("weather unavailable", exc_info=True)
        return None


class CurrencyOut(Model):
    currency: str | None
    country: str | None


@router.get("/currency")
async def currency_for(auth: TripAuth, web: Runtime, place: str = "") -> CurrencyOut:
    """The currency spent where a trip goes ("Tokyo" is JPY), so a new trip needn't ask.
    Both null when the place isn't found, or its country isn't one Nexus knows."""
    del auth  # signed in only; nothing of the user's is read
    if web.weather is None or not place.strip():
        return CurrencyOut(currency=None, country=None)
    try:
        spot = await web.weather.spot(place[:80])
    except WeatherError:
        log.info("place lookup unavailable", exc_info=True)
        return CurrencyOut(currency=None, country=None)
    if spot is None:
        return CurrencyOut(currency=None, country=None)
    return CurrencyOut(currency=currency_of(spot.country_code), country=spot.country)


@router.post("/trips/{trip_id}/packing/suggest")
async def suggest_packing(trip_id: str, auth: TripAuth, web: Runtime) -> TripOut:
    """Adds what a trip like this usually needs, from the weather when it's known."""
    opened = await _open(web, auth, trip_id)
    today = _today(auth, web)
    current = await trip_cases.get_trip(web.uow(), opened.access.owner_id, _uuid(trip_id))
    weather = await _weather(web, current, today)
    trip = await trip_cases.suggest_packing(
        web.uow(),
        opened.owner,
        current.id,
        latitude=weather.place.latitude if weather else None,
        outlook=weather.outlook() if weather else None,
        now=web.clock(),
    )
    await _note(web, opened, "added suggestions to the packing list")
    return await _with_photo(web, trip, today, **_viewer(opened))


# --- the Prep tab: to-dos, cover and documents ----------------------------------------------

# Everything here is for anyone on the trip, owner, member or guest, as packing is: it is
# plan data. What a cover cost is the owner's money, so a member never sees it, never sets
# it and can't log it.


async def _prep_out(
    web: WebRuntime, opened: access_cases.Opened, trip_id: UUID, trip: Trip | None = None
) -> PrepOut:
    owner = opened.access.owner_id
    current = trip or await trip_cases.get_trip(web.uow(), owner, trip_id)
    covers = await prep_cases.list_covers(web.uow(), owner, trip_id)
    member = not opened.access.is_owner
    return PrepOut(
        todos=[_todo(t) for t in current.todos],
        covers=[_cover(c, member=member) for c in covers],
        prep_suggestions=[
            _suggestion(x) for x in prep_cases.suggestions_for(current, opened.owner, covers)
        ],
    )


class TodoIn(Model):
    id: str | None = Field(None, max_length=16)  # left out for a new one
    text: str = Field(max_length=MAX_TODO)
    due: date | None = None
    done: bool = False


class TodosIn(Model):
    todos: list[TodoIn] = Field(max_length=MAX_TODOS)


@router.put("/trips/{trip_id}/todos")
async def set_todos(trip_id: str, body: TodosIn, auth: TripAuth, web: Runtime) -> PrepOut:
    """The whole to-do list, ticks and due dates included (like the packing list). A to-do
    due tomorrow gets one reminder in the morning, unless it is done."""
    opened = await _open(web, auth, trip_id)
    trip = await prep_cases.set_todos(
        web.uow(),
        opened.owner,
        _uuid(trip_id),
        [Todo(t.id or "", t.text, t.due, t.done) for t in body.todos],
        now=web.clock(),
    )
    await _note(web, opened, "changed the to-do list")
    return await _prep_out(web, opened, trip.id, trip)


class DismissIn(Model):
    key: str = Field(max_length=20)


@router.post("/trips/{trip_id}/prep/dismiss")
async def dismiss_suggestion(
    trip_id: str, body: DismissIn, auth: TripAuth, web: Runtime
) -> PrepOut:
    """ "Not needed" for a prep suggestion (one of: {keys}). Safe to repeat."""
    opened = await _open(web, auth, trip_id)
    trip = await prep_cases.dismiss(
        web.uow(), opened.owner, _uuid(trip_id), body.key, now=web.clock()
    )
    await _note(web, opened, "marked a prep suggestion as not needed")
    return await _prep_out(web, opened, trip.id, trip)


@router.delete("/trips/{trip_id}/prep/dismiss/{key}")
async def restore_suggestion(trip_id: str, key: str, auth: TripAuth, web: Runtime) -> PrepOut:
    """Takes "Not needed" back: the suggestion is offered again (if it still applies)."""
    opened = await _open(web, auth, trip_id)
    trip = await prep_cases.dismiss(
        web.uow(), opened.owner, _uuid(trip_id), key, now=web.clock(), undo=True
    )
    await _note(web, opened, "brought back a prep suggestion")
    return await _prep_out(web, opened, trip.id, trip)


class CoverIn(Model):
    """A cover or document. A cost may be in any currency (the home one if left out); only
    the trip's owner may give one."""

    kind: CoverKind
    name: str = Field(min_length=1, max_length=MAX_COVER_NAME)
    reference: str | None = Field(None, max_length=MAX_COVER_REFERENCE)
    phone: str | None = Field(None, max_length=MAX_COVER_PHONE)
    starts: date | None = None
    ends: date | None = None
    cost: str | None = Field(None, max_length=32)
    currency: str | None = Field(None, pattern="^[A-Za-z]{3}$")
    note: str | None = Field(None, max_length=MAX_COVER_NOTE)


def _cover_draft(user: User, body: CoverIn) -> CoverDraft:
    cost = None
    if body.cost is not None and body.cost.strip():
        cost = Money.of(body.cost.replace(",", ""), (body.currency or user.home_currency).upper())
    return CoverDraft(
        kind=body.kind,
        name=body.name,
        reference=body.reference,
        phone=body.phone,
        starts=body.starts,
        ends=body.ends,
        cost=cost,
        note=body.note,
    )


def _no_cover_cost_for_members(opened: access_cases.Opened, body: CoverIn) -> None:
    """What a cover cost is the owner's money: a member can't set it."""
    if not opened.access.is_owner and (
        (body.cost is not None and body.cost.strip()) or body.currency
    ):
        raise Forbidden(access_cases.OWNER_ONLY)


@router.post("/trips/{trip_id}/covers", status_code=201)
async def add_cover(trip_id: str, body: CoverIn, auth: TripAuth, web: Runtime) -> CoverOut:
    """Adds cover or a document. A member can't give a cost (403)."""
    opened = await _open(web, auth, trip_id)
    _no_cover_cost_for_members(opened, body)
    cover = await prep_cases.add_cover(
        web.uow(), opened.owner, _uuid(trip_id), _cover_draft(opened.owner, body), now=web.clock()
    )
    await _note(web, opened, f"added {cover.name} to cover and documents")
    return _cover(cover, member=not opened.access.is_owner)


@router.put("/trips/{trip_id}/covers/{cover_id}")
async def edit_cover(
    trip_id: str, cover_id: str, body: CoverIn, auth: TripAuth, web: Runtime
) -> CoverOut:
    """Changes a cover. A member can't give a cost (403), and the cover keeps the cost
    it had."""
    opened = await _open(web, auth, trip_id)
    _no_cover_cost_for_members(opened, body)
    cover = await prep_cases.edit_cover(
        web.uow(),
        opened.owner,
        _uuid(trip_id),
        _uuid(cover_id, "cover"),
        _cover_draft(opened.owner, body),
        now=web.clock(),
        keep_cost=not opened.access.is_owner,
    )
    await _note(web, opened, f"changed {cover.name} in cover and documents")
    return _cover(cover, member=not opened.access.is_owner)


@router.delete("/trips/{trip_id}/covers/{cover_id}", status_code=204)
async def delete_cover(trip_id: str, cover_id: str, auth: TripAuth, web: Runtime) -> None:
    """Forgets a cover. An expense logged for it stays in the ledger."""
    opened = await _open(web, auth, trip_id)
    cover = await prep_cases.delete_cover(
        web.uow(), opened.owner, _uuid(trip_id), _uuid(cover_id, "cover")
    )
    await _note(web, opened, f"removed {cover.name} from cover and documents")


@router.post("/trips/{trip_id}/covers/{cover_id}/log")
async def log_cover(trip_id: str, cover_id: str, auth: Auth, web: Runtime) -> CoverOut:
    """Records the cover's cost as an expense (Travel, to the cover's name) that counts
    towards the trip. Owner only. Nexus pays nothing: this only records. 409 when it is
    logged already, 422 when the cover has no cost."""
    opened = await _open(web, auth, trip_id, owner_only=True)
    cover, _ = await prep_cases.log_cover(
        web.uow(), opened.owner, _uuid(trip_id), _uuid(cover_id, "cover"), now=web.clock()
    )
    return _cover(cover)


class WeatherDayOut(Model):
    day: date
    high: float | None
    low: float | None
    rain: int | None  # chance of rain, %
    summary: str | None  # "Light rain"
    code: int | None


class WeatherOut(Model):
    place: str  # "Tokyo, Japan"
    kind: str  # forecast, or typical (the same dates in recent years)
    years: int  # how many years "typical" averages
    days: list[WeatherDayOut]


@router.get("/trips/{trip_id}/weather")
async def trip_weather(trip_id: str, auth: TripAuth, web: Runtime) -> WeatherOut | None:
    """The forecast once it reaches the trip, else the same dates in recent years.
    None when the trip is over or the weather isn't available."""
    opened = await _open(web, auth, trip_id)
    trip = await trip_cases.get_trip(web.uow(), opened.access.owner_id, _uuid(trip_id))
    weather = await _weather(web, trip, _today(auth, web))
    if weather is None or not weather.days:
        return None
    where = weather.place
    return WeatherOut(
        place=f"{where.name}, {where.country}" if where.country else where.name,
        kind=weather.kind.value,
        years=YEARS,
        days=[
            WeatherDayOut(
                day=d.day,
                high=d.high,
                low=d.low,
                rain=d.rain,
                summary=describe(d.code),
                code=d.code,
            )
            for d in weather.days
        ],
    )
