"""Bookings, loose and on a trip."""

import base64
import binascii
from datetime import date
from uuid import UUID

from fastapi import APIRouter
from pydantic import Field

from nexus.application import bookings as booking_cases
from nexus.application import trip_access as access_cases
from nexus.application import trips as trip_cases
from nexus.application.demo import Use
from nexus.channels.web.investments_api import MAX_IMAGE_CHARS
from nexus.channels.web.security import Auth, Runtime, TripAuth, WebRuntime, demo_use, limit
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
from nexus.domain.bookings import Booking
from nexus.domain.errors import Forbidden, InvalidInput
from nexus.domain.ledger import User
from nexus.domain.money import Money

router = APIRouter(prefix=PREFIX)


@router.get("/bookings")
async def loose_bookings(auth: Auth, web: Runtime) -> list[BookingOut]:
    """Bookings from email that aren't on a trip."""
    return [_booking(b) for b in await booking_cases.unattached(web.uow(), auth.user.id)]


class BookingTripIn(Model):
    trip_id: UUID | None


@router.put("/bookings/{booking_id}/trip", status_code=204)
async def set_booking_trip(booking_id: str, body: BookingTripIn, auth: Auth, web: Runtime) -> None:
    await _open_booking(web, auth, booking_id, owner_only=True)
    await booking_cases.attach(
        web.uow(), auth.user.id, _uuid(booking_id, "booking"), body.trip_id, now=web.clock()
    )


@router.delete("/bookings/{booking_id}", status_code=204)
async def delete_booking(booking_id: str, auth: TripAuth, web: Runtime) -> None:
    opened = await _open_booking(web, auth, booking_id)
    await booking_cases.delete_booking(
        web.uow(), opened.access.owner_id, _uuid(booking_id, "booking")
    )
    if opened.booking is not None:
        await _note(web, opened, f"removed {opened.booking.draft.title}")


class SegmentIn(Model):
    number: str | None = Field(None, max_length=20)
    origin: str | None = Field(None, max_length=80)
    destination: str | None = Field(None, max_length=80)
    departs: str | None = Field(None, max_length=20)  # YYYY-MM-DDTHH:MM, local
    arrives: str | None = Field(None, max_length=20)


class BookingIn(Model):
    """An itinerary entry by hand: a flight or train (its legs), a hotel stay, or a
    plan (a name, a day and maybe a time and place). Cost in any currency."""

    kind: str = Field(pattern="^(flight|hotel|rail|activity)$")
    provider: str | None = Field(None, max_length=80)
    segments: list[SegmentIn] = Field(default_factory=list, max_length=6)
    hotel: str | None = Field(None, max_length=120)
    address: str | None = Field(None, max_length=200)
    check_in: str | None = Field(None, max_length=10)
    check_out: str | None = Field(None, max_length=10)
    name: str | None = Field(None, max_length=120)
    day: str | None = Field(None, max_length=10)
    at: str | None = Field(None, max_length=5)
    note: str | None = Field(None, max_length=300)
    reference: str | None = Field(None, max_length=40)
    booked_via: str | None = Field(None, max_length=80)
    category: str | None = Field(None, max_length=30)
    cost: str | None = Field(None, max_length=32)
    currency: str | None = Field(None, pattern="^[A-Za-z]{3}$")
    # Each of these, left out of an edit, keeps what the entry had: a Google Maps place
    # id, a plan's end time (HH:MM), a link (a public https address) and a list name.
    place_id: str | None = Field(None, max_length=512)
    ends_at: str | None = Field(None, max_length=5)
    link: str | None = Field(None, max_length=500)
    list_name: str | None = Field(None, max_length=30)
    # The user's own pin on the map, for a plan with no Google Maps place (kept if left
    # out of an edit; dropped once a place is linked).
    lat: float | None = Field(None, ge=-90, le=90)
    lng: float | None = Field(None, ge=-180, le=180)


_KEPT_IF_LEFT_OUT = ("place_id", "ends_at", "link", "list_name", "lat", "lng")


def _details(body: BookingIn) -> dict[str, object]:
    found = _fields(body)
    for key in _KEPT_IF_LEFT_OUT:
        if key in body.model_fields_set:
            found[key] = getattr(body, key)
    return found


def _fields(body: BookingIn) -> dict[str, object]:
    return {
        "kind": body.kind,
        "provider": body.provider,
        "segments": [
            {
                "number": s.number,
                "from": s.origin,
                "to": s.destination,
                "departs": s.departs,
                "arrives": s.arrives,
            }
            for s in body.segments
        ],
        "hotel": body.hotel,
        "address": body.address,
        "check_in": body.check_in,
        "check_out": body.check_out,
        "name": body.name,
        "day": body.day,
        "at": body.at,
        "note": body.note,
        "reference": body.reference,
        "booked_via": body.booked_via,
        "category": body.category,
    }


def _cost(user: User, body: BookingIn) -> Money | None:
    if body.cost is None or not body.cost.strip():
        return None
    return Money.of(body.cost.replace(",", ""), (body.currency or user.home_currency).upper())


def _no_cost_for_members(opened: access_cases.Opened, body: BookingIn) -> None:
    """What an entry cost is the owner's money: a member can't set it."""
    if not opened.access.is_owner and (
        (body.cost is not None and body.cost.strip()) or body.currency
    ):
        raise Forbidden(access_cases.OWNER_ONLY)


@router.post("/trips/{trip_id}/bookings", status_code=201)
async def add_booking(trip_id: str, body: BookingIn, auth: TripAuth, web: Runtime) -> BookingOut:
    """An entry on the itinerary. A member can't give a cost (403)."""
    opened = await _open(web, auth, trip_id)
    _no_cost_for_members(opened, body)
    booking = await booking_cases.add_manual(
        web.uow(), opened.access.owner_id, _uuid(trip_id), _details(body),
        _cost(opened.owner, body), now=web.clock(),
    )  # fmt: skip
    await _note(web, opened, f"added {booking.draft.title}")
    return _booking(booking, member=not opened.access.is_owner)


@router.put("/bookings/{booking_id}")
async def edit_booking(
    booking_id: str, body: BookingIn, auth: TripAuth, web: Runtime
) -> BookingOut:
    """Changes an entry. A member can't give a cost (403), and the entry keeps the cost
    it had."""
    opened = await _open_booking(web, auth, booking_id)
    _no_cost_for_members(opened, body)
    booking = await booking_cases.edit_booking(
        web.uow(), opened.access.owner_id, _uuid(booking_id, "booking"), _details(body),
        _cost(opened.owner, body), keep_cost=not opened.access.is_owner,
    )  # fmt: skip
    await _note(web, opened, f"changed {booking.draft.title}")
    return _booking(booking, member=not opened.access.is_owner)


class MoveIn(Model):
    day: date | None  # None: back to places to visit
    after: UUID | None = None  # the entry it goes right after there; None: first


@router.put("/bookings/{booking_id}/move")
async def move_booking(booking_id: str, body: MoveIn, auth: TripAuth, web: Runtime) -> BookingOut:
    """A plan or place to visit moved to a day (or back to places to visit), right
    after another entry there. Flights, trains and hotel nights stay put."""
    opened = await _open_booking(web, auth, booking_id)
    moved = await booking_cases.move_entry(
        web.uow(), opened.access.owner_id, _uuid(booking_id, "booking"), body.day, body.after
    )
    await _note(web, opened, await _moved(web, opened, moved))
    return _booking(moved, member=not opened.access.is_owner)


async def _moved(web: WebRuntime, opened: access_cases.Opened, moved: Booking) -> str:
    """ "moved Senso-ji to Day 2", or "put Senso-ji back in the ideas"."""
    title = moved.draft.title
    day = moved.draft.day
    if day is None or moved.trip_id is None:
        return f"put {title} back in the ideas"
    trip = await trip_cases.get_trip(web.uow(), opened.access.owner_id, moved.trip_id)
    return f"moved {title} to Day {(day - trip.start).days + 1}"


class ScreenshotIn(Model):
    image: str = Field(min_length=1, max_length=MAX_IMAGE_CHARS)  # base64
    mime_type: str = Field(pattern="^image/(png|jpeg|webp)$")
    caption: str | None = Field(None, max_length=300)


class ScreenshotOut(Model):
    added: list[BookingOut]
    repeated: int  # already on the itinerary, not added again
    message: str


@router.post("/trips/{trip_id}/screenshot")
async def read_screenshot(
    trip_id: str, body: ScreenshotIn, auth: TripAuth, web: Runtime
) -> ScreenshotOut:
    """A screenshot of bookings or plans read onto this trip's itinerary. The image is
    only held for this request. For a member, any prices on it are left out."""
    opened = await _open(web, auth, trip_id)
    limit(web, auth, "import")
    await demo_use(web, auth, Use.PHOTO)
    try:
        image = base64.b64decode(body.image, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise InvalidInput("that image didn't arrive whole; try again") from exc
    member = not opened.access.is_owner
    result = await web.service.read_trip_screenshot(
        opened.access.owner_id,
        image,
        body.mime_type,
        body.caption,
        trip_id=_uuid(trip_id),
        with_costs=not member,
    )
    if result is None:  # pragma: no cover - asked, so never None
        raise InvalidInput("I couldn't find any bookings or plans in that screenshot")
    if result.saved:
        await _note(web, opened, "read a screenshot onto the itinerary")
    return ScreenshotOut(
        added=[_booking(s.booking, member=member) for s in result.saved],
        repeated=result.repeated,
        message=booking_cases.describe_screenshot(result),
    )
