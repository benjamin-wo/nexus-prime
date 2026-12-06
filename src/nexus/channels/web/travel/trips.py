"""Trips: list, create, read, edit, delete, and the expenses on them."""

import asyncio
from datetime import date

from fastapi import APIRouter, Response
from pydantic import Field

from nexus.application import destination_photos as photo_cases
from nexus.application import places as place_cases
from nexus.application import trip_access as access_cases
from nexus.application import trips as trip_cases
from nexus.channels.web.security import Auth, Runtime, TripAuth, WebRuntime
from nexus.channels.web.travel.shapes import (
    PREFIX,
    Model,
    TripDetailOut,
    TripIn,
    TripOut,
    _detail,
    _draft,
    _note,
    _open,
    _plan_detail,
    _today,
    _trip,
    _trip_of,
    _uuid,
)
from nexus.domain.errors import NotFound
from nexus.domain.ledger import User
from nexus.domain.trips import (
    MAX_DAY_LABEL,
    MAX_NOTES,
    MAX_STOP_NAME,
    MAX_STOPS,
    GettingAround,
    Stop,
)

router = APIRouter(prefix=PREFIX)


@router.get("/trips")
async def list_trips(auth: TripAuth, web: Runtime) -> list[TripOut]:
    """The user's own trips and the ones they were added to (money left out of those,
    each with its owner's name)."""
    today = _today(auth, web)
    trips = await trip_cases.list_trips(web.uow(), auth.user.id)
    shared = await access_cases.shared_trips(web.uow(), auth.user.id)
    photos = await photo_cases.photos_of(web.uow(), [*trips, *(t for t, _ in shared)])
    own = [_trip(t, today, photos, owner_name=auth.user.display_name) for t in trips]
    others = [_trip(t, today, photos, member=True, owner_name=name) for t, name in shared]
    return sorted(
        [*own, *others],
        key=lambda t: (t.start, t.end, str(t.id)),
        reverse=True,
    )


@router.post("/trips", status_code=201)
async def create_trip(body: TripIn, auth: Auth, web: Runtime) -> TripOut:
    trip = await trip_cases.create_trip(
        web.uow(), auth.user, _draft(auth.user, body), now=web.clock()
    )
    return _trip(trip, _today(auth, web), owner_name=auth.user.display_name)


@router.get("/next")
async def next_trip(auth: Auth, web: Runtime) -> TripDetailOut | None:
    """The trip that's on or coming up, for Home."""
    view = await trip_cases.next_trip(web.uow, web.rates, auth.user, now=web.clock())
    if view is None:
        return None
    return await _detailed(view, web, auth.user)


async def _detailed(view: trip_cases.TripView, web: WebRuntime, user: User) -> TripDetailOut:
    # Google Maps (kept in memory) and the database are asked at the same time.
    suggested, photos = await asyncio.gather(
        place_cases.suggested_stops(web.places, user.id, view.trip, view.bookings),
        photo_cases.photos_of(web.uow(), [view.trip]),
    )
    return _detail(view, web, photos, suggested, owner=user)


@router.get("/trips/{trip_id}")
async def get_trip(trip_id: str, auth: TripAuth, web: Runtime) -> TripDetailOut:
    """The trip page. The owner gets everything; a member gets the plan only, with no
    budget, spending, who owes what or what anything cost."""
    opened = await _open(web, auth, trip_id)
    if opened.access.is_owner:
        view = await trip_cases.trip_view(
            web.uow, web.rates, opened.owner, _uuid(trip_id), now=web.clock()
        )
        return await _detailed(view, web, opened.owner)
    plan = await access_cases.plan_view(
        web.uow(), opened.owner.id, _uuid(trip_id), auth.user, now=web.clock()
    )
    suggested = await place_cases.suggested_stops(
        web.places, auth.user.id, plan.trip, plan.bookings
    )
    photos = await photo_cases.photos_of(web.uow(), [plan.trip])
    return _plan_detail(plan, opened, web, photos, suggested)


@router.get("/photos/{photo_id}")
async def photo(photo_id: str, auth: TripAuth, web: Runtime) -> Response:
    """A trip header photo. Photos are shared by every trip to a place and never
    change, so the browser keeps them."""
    found = await photo_cases.photo_file(web.uow(), _uuid(photo_id, "photo"))
    if found is None:
        raise NotFound("no photo with that id")
    data, mime = found
    return Response(
        data,
        media_type=mime,
        headers={
            "Cache-Control": "private, max-age=31536000, immutable",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.put("/trips/{trip_id}")
async def update_trip(trip_id: str, body: TripIn, auth: Auth, web: Runtime) -> TripOut:
    """Owner only. A member changes the notes through ``PUT /trips/{id}/notes``."""
    opened = await _open(web, auth, trip_id, owner_only=True)
    before = await trip_cases.get_trip(web.uow(), opened.owner.id, _uuid(trip_id))
    trip = await trip_cases.update_trip(
        web.uow(), auth.user, _uuid(trip_id), _draft(auth.user, body), now=web.clock()
    )
    if trip.notes != before.notes:
        await _note(web, opened, "changed the notes")
    if (trip.destination, trip.start, trip.end) != (before.destination, before.start, before.end):
        await _note(web, opened, "changed the trip's name or dates")
    return _trip(trip, _today(auth, web), owner_name=auth.user.display_name)


class NotesIn(Model):
    notes: str | None = Field(None, max_length=MAX_NOTES)


@router.put("/trips/{trip_id}/notes")
async def set_notes(trip_id: str, body: NotesIn, auth: TripAuth, web: Runtime) -> TripOut:
    """Replaces the trip's notes (blank clears them) and nothing else about the trip.
    This is how a member edits the notes: ``PUT /trips/{id}`` changes dates, budget and
    more, so it stays the owner's."""
    opened = await _open(web, auth, trip_id)
    trip = await trip_cases.set_notes(
        web.uow(), opened.owner, _uuid(trip_id), body.notes, now=web.clock()
    )
    await _note(web, opened, "changed the notes")
    return _trip_of(opened, trip, _today(auth, web))


class DayLabelIn(Model):
    label: str | None = Field(None, max_length=MAX_DAY_LABEL)


@router.put("/trips/{trip_id}/days/{day}")
async def label_day(
    trip_id: str, day: date, body: DayLabelIn, auth: TripAuth, web: Runtime
) -> TripOut:
    """Names a day of the trip, such as the city ("Busan"); blank clears it."""
    opened = await _open(web, auth, trip_id)
    trip = await trip_cases.set_day_label(
        web.uow(), opened.owner, _uuid(trip_id), day, body.label, now=web.clock()
    )
    number = (day - trip.start).days + 1
    label = trip.day_labels.get(day)
    await _note(
        web,
        opened,
        f'named Day {number} "{label}"' if label else f"cleared the name of Day {number}",
    )
    return _trip_of(opened, trip, _today(auth, web))


class StopIn(Model):
    name: str = Field(min_length=1, max_length=MAX_STOP_NAME)
    start: date
    end: date


class StopsIn(Model):
    stops: list[StopIn] = Field(max_length=MAX_STOPS)  # empty: back to the suggested ones


@router.put("/trips/{trip_id}/stops")
async def set_stops(trip_id: str, body: StopsIn, auth: TripAuth, web: Runtime) -> TripOut:
    """Sets the trip's stops (a city or area per stretch of days, in date order, inside
    the trip, only a travel day shared); none goes back to the ones the hotels suggest."""
    opened = await _open(web, auth, trip_id)
    trip = await trip_cases.set_stops(
        web.uow(),
        opened.owner,
        _uuid(trip_id),
        [Stop(s.name, s.start, s.end) for s in body.stops],
        now=web.clock(),
    )
    await _note(web, opened, "changed the stops")
    return _trip_of(opened, trip, _today(auth, web))


class GettingAroundIn(Model):
    by: GettingAround  # transit or car


@router.put("/trips/{trip_id}/getting-around")
async def getting_around(
    trip_id: str, body: GettingAroundIn, auth: TripAuth, web: Runtime
) -> TripOut:
    """Public transport or a hire car: how longer hops go unless one was picked."""
    opened = await _open(web, auth, trip_id)
    trip = await trip_cases.set_getting_around(
        web.uow(), opened.owner, _uuid(trip_id), body.by, now=web.clock()
    )
    way = "a hire car" if body.by is GettingAround.CAR else "public transport"
    await _note(web, opened, f"changed how the trip gets about to {way}")
    return _trip_of(opened, trip, _today(auth, web))


@router.delete("/trips/{trip_id}", status_code=204)
async def delete_trip(trip_id: str, auth: Auth, web: Runtime) -> None:
    await _open(web, auth, trip_id, owner_only=True)
    await trip_cases.delete_trip(web.uow(), auth.user.id, _uuid(trip_id))


@router.post("/trips/{trip_id}/expenses/{transaction_id}", status_code=204)
async def add_expense(trip_id: str, transaction_id: str, auth: Auth, web: Runtime) -> None:
    await _open(web, auth, trip_id, owner_only=True)
    await trip_cases.add_expense(
        web.uow(),
        auth.user.id,
        _uuid(trip_id),
        _uuid(transaction_id, "transaction"),
        now=web.clock(),
    )


@router.delete("/trips/{trip_id}/expenses/{transaction_id}", status_code=204)
async def remove_expense(trip_id: str, transaction_id: str, auth: Auth, web: Runtime) -> None:
    await _open(web, auth, trip_id, owner_only=True)
    await trip_cases.remove_expense(
        web.uow(),
        auth.user.id,
        _uuid(trip_id),
        _uuid(transaction_id, "transaction"),
        now=web.clock(),
    )
