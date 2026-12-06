"""Google Maps places, ideas and the hops between stops."""

from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import Field

from nexus.application import places as place_cases
from nexus.application import routes as route_cases
from nexus.application.places import Places, PlacesError
from nexus.application.routes import Routes
from nexus.channels.web.security import Auth, Runtime, TripAuth, WebRuntime, demo_use
from nexus.channels.web.travel.shapes import (
    PREFIX,
    BookingOut,
    Model,
    _booking,
    _note,
    _open,
    _open_booking,
    _uuid,
)
from nexus.domain.errors import InvalidInput, NotFound
from nexus.domain.places import Place
from nexus.domain.routes import Mode
from nexus.domain.trips import (
    MAX_STOP_NAME,
)

router = APIRouter(prefix=PREFIX)


# --- Google Maps places ------------------------------------------------------------------


class ReviewOut(Model):
    rating: int | None
    text: str
    author: str | None
    author_url: str | None
    when: str | None


class PlaceOut(Model):
    """A place as Google Maps shows it. Fetched when shown, never stored (but its id)."""

    id: str
    name: str
    address: str | None
    kind: str | None
    rating: Decimal | None
    ratings: int | None
    price: str | None  # Inexpensive, Moderate…
    maps_url: str | None
    website: str | None
    phone: str | None
    summary: str | None
    status: str | None
    hours: list[str]  # the regular week, as Google words it
    reviews: list[ReviewOut]
    photo_url: str | None = None  # a thumbnail served by this API
    photo_author: str | None = None  # who took it, credited where it's shown
    photo_author_url: str | None = None
    lat: float | None = None  # where it is, for the trip map (fetched, never stored)
    lng: float | None = None
    area: str | None = None  # its neighbourhood ("Gion"), fetched with it, never stored
    city: str | None = None  # its city ("Kyoto"), likewise


def _place(p: Place) -> PlaceOut:
    return PlaceOut(
        id=p.id,
        name=p.name,
        address=p.address,
        kind=p.kind,
        rating=p.rating,
        ratings=p.ratings,
        price=p.price,
        maps_url=p.maps_url,
        website=p.website,
        phone=p.phone,
        summary=p.summary,
        status=p.status,
        hours=list(p.hours),
        reviews=[
            ReviewOut(
                rating=r.rating, text=r.text, author=r.author, author_url=r.author_url, when=r.when
            )
            for r in p.reviews
        ],
        photo_url=f"/api/travel/places/{p.id}/photo" if p.photo else None,
        photo_author=p.photo.author if p.photo else None,
        photo_author_url=p.photo.author_url if p.photo else None,
        lat=p.location.lat if p.location else None,
        lng=p.location.lng if p.location else None,
        area=p.area,
        city=p.city,
    )


def _places(web: WebRuntime) -> Places:
    if web.places is None:
        raise NotFound("Google Maps places aren't set up")
    return web.places


_SILENT = "Google Maps isn't answering right now; try again in a bit."


async def _scope(
    auth: Auth | TripAuth,
    web: WebRuntime,
    trip_id: str | None,
    stop: str | None,
    day: date | None,
) -> place_cases.SearchScope | None:
    """Where a search looks, for the trip it's about; None without a trip."""
    if not trip_id:
        if stop or day:
            raise InvalidInput("a stop or a day needs a trip_id")
        return None
    opened = await _open(web, auth, trip_id)
    _, scope = await place_cases.search_scope(
        web.uow(), web.places, opened.access.owner_id, _uuid(trip_id), stop=stop, day=day
    )
    return scope


@router.get("/places/search")
async def search_places(
    auth: TripAuth,
    web: Runtime,
    q: str = Query(min_length=1, max_length=120),
    trip_id: str | None = None,
    stop: str | None = Query(None, max_length=MAX_STOP_NAME),
    day: date | None = None,
) -> list[PlaceOut]:
    """Places on Google Maps, narrowed to the trip's destination when a trip is given.
    With ``stop`` (one of the trip's stops) the search is in that stop instead; with
    ``day`` (inside the trip) it also leans towards the places planned that day. Both
    need ``trip_id``: 422 without it, for a stop that isn't the trip's or a day outside
    it."""
    places = _places(web)
    scope = await _scope(auth, web, trip_id, stop, day)
    try:
        found = await places.search(
            auth.user.id,
            place_cases.query_for(q, scope.place if scope else None),
            scope.near if scope else None,
        )
    except PlacesError as exc:
        raise HTTPException(status_code=502, detail=_SILENT) from exc
    return [_place(p) for p in found]


class IdeaSourceOut(Model):
    url: str
    title: str


class IdeaOut(Model):
    name: str
    area: str | None
    kind: str | None  # Food, Sight, Shopping, Nature, Nightlife, Museum or Activity
    why: str  # from the source, in its words
    source: IdeaSourceOut
    place: PlaceOut | None  # its Google Maps match, when there is one


class IdeasOut(Model):
    query: str
    destination: str
    ideas: list[IdeaOut]


@router.get("/trips/{trip_id}/ideas")
async def trip_ideas(
    trip_id: str,
    auth: TripAuth,
    web: Runtime,
    q: str = Query(min_length=1, max_length=120),
    stop: str | None = Query(None, max_length=MAX_STOP_NAME),
    day: date | None = None,
) -> IdeasOut:
    """Ideas for the trip from travel guides and articles: named places, each with the
    page it came from and its Google Maps match. Nothing is saved. With ``stop`` or
    ``day`` they are for that stop (or the area of that day's plans, in its stop)
    instead of the whole trip; the same 422s as the place search."""
    opened = await _open(web, auth, trip_id)
    if web.ideas is None:
        raise NotFound("quick ideas aren't set up")
    _, scope = await place_cases.search_scope(
        web.uow(), web.places, opened.access.owner_id, _uuid(trip_id), stop=stop, day=day
    )
    await demo_use(web, auth)
    found = await web.ideas.find(auth.user.id, scope.place, q)
    return IdeasOut(
        query=found.query,
        destination=found.destination,
        ideas=[
            IdeaOut(
                name=i.name,
                area=i.area,
                kind=i.kind,
                why=i.why,
                source=IdeaSourceOut(url=i.source.url, title=i.source.title),
                place=_place(i.place) if i.place else None,
            )
            for i in found.ideas
        ],
    )


@router.get("/places/{place_id}")
async def get_place(place_id: str, auth: TripAuth, web: Runtime) -> PlaceOut:
    """One place with its regular hours and a few reviews."""
    try:
        return _place(await _places(web).details(auth.user.id, place_id))
    except PlacesError as exc:
        raise HTTPException(status_code=502, detail=_SILENT) from exc


@router.get("/places/{place_id}/photo")
async def place_photo(place_id: str, auth: TripAuth, web: Runtime) -> Response:
    """A place's thumbnail from Google Maps, fetched for the page (never stored)."""
    try:
        data, mime, _ = await _places(web).photo(auth.user.id, place_id)
    except PlacesError as exc:
        raise HTTPException(status_code=502, detail=_SILENT) from exc
    return Response(
        data,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=1800", "X-Content-Type-Options": "nosniff"},
    )


class StationStopOut(Model):
    day: date
    side: str  # "from": left from that day; "to": landed at that day


class LinkedPlaceOut(Model):
    booking_id: UUID
    place: PlaceOut
    warning: str | None  # usually closed that day, or not open at the planned time
    # For a flight's or train's airport or station: its name, and when it's used.
    station: str | None = None
    stops: list[StationStopOut] = Field(default_factory=list)


@router.get("/trips/{trip_id}/places")
async def trip_places(trip_id: str, auth: TripAuth, web: Runtime) -> list[LinkedPlaceOut]:
    """Google Maps details for the itinerary entries linked to a place."""
    opened = await _open(web, auth, trip_id)
    found = await place_cases.trip_places(
        web.uow(), _places(web), opened.access.owner_id, _uuid(trip_id)
    )
    return [
        LinkedPlaceOut(
            booking_id=f.booking_id,
            place=_place(f.place),
            warning=f.warning,
            station=f.station,
            stops=[StationStopOut(day=d, side=side) for d, side in f.stops],
        )
        for f in found
    ]


class HopOut(Model):
    """Getting from one of a day's stops to the next."""

    start_id: UUID  # the itinerary entries at either end
    end_id: UUID
    start: str
    end: str
    mode: Mode  # walk, transit or drive
    minutes: int | None  # None: Google found no way to get there like that
    metres: int | None
    tight: bool  # takes longer than the time between the two plans
    directions: str  # Google Maps directions
    beside_airport: bool  # between an airport and a place right by it: not shown or timed


def _hop(h: route_cases.HopTime) -> HopOut:
    return HopOut(
        start_id=h.hop.start.booking_id,
        end_id=h.hop.end.booking_id,
        start=h.hop.start.title,
        end=h.hop.end.title,
        mode=h.mode,
        minutes=h.minutes,
        metres=h.metres,
        tight=h.tight,
        directions=h.directions,
        beside_airport=h.beside_airport,
    )


def _routes(web: WebRuntime) -> tuple[Places, Routes]:
    if web.places is None or web.routes is None:
        raise NotFound("travel times aren't set up")
    return web.places, web.routes


@router.get("/trips/{trip_id}/days/{day}/hops")
async def day_hops(trip_id: str, day: date, auth: TripAuth, web: Runtime) -> list[HopOut]:
    """How long it takes between each of the day's stops: the way picked for a hop,
    else the usual way for the distance (walking when it's short, else public
    transport or the trip's hire car). Airports and stations are looked up once."""
    opened = await _open(web, auth, trip_id)
    places, routes = _routes(web)
    found = await route_cases.hop_times(
        web.uow, places, routes, opened.access.owner_id, _uuid(trip_id), day
    )
    return [_hop(h) for h in found]


@router.get("/trips/{trip_id}/days/{day}/hops/{start_id}/{end_id}")
async def day_hop(
    trip_id: str, day: date, start_id: str, end_id: str, mode: Mode, auth: TripAuth, web: Runtime
) -> HopOut:
    """One hop of the day, the way the user picked; kept for next time."""
    opened = await _open(web, auth, trip_id)
    _, routes = _routes(web)
    try:
        found = await route_cases.hop_time(
            web.uow,
            routes,
            opened.access.owner_id,
            _uuid(trip_id),
            day,
            _uuid(start_id, "booking"),
            _uuid(end_id, "booking"),
            mode,
        )
    except route_cases.RoutesError as exc:
        raise HTTPException(status_code=502, detail=_SILENT) from exc
    return _hop(found)


class PlaceLinkIn(Model):
    place_id: str | None = Field(None, max_length=512)  # None unlinks


@router.put("/bookings/{booking_id}/place")
async def link_place(
    booking_id: str, body: PlaceLinkIn, auth: TripAuth, web: Runtime
) -> BookingOut:
    opened = await _open_booking(web, auth, booking_id)
    booking = await place_cases.link_place(
        web.uow(), opened.access.owner_id, _uuid(booking_id, "booking"), body.place_id
    )
    await _note(web, opened, f"changed the place for {booking.draft.title}")
    return _booking(booking, member=not opened.access.is_owner)
