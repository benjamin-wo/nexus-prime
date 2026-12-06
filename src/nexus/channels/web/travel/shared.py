"""The read-only trip a share link opens."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import Field

from nexus.application import destination_photos as photo_cases
from nexus.application import trips as trip_cases
from nexus.channels.web.security import Runtime, WebRuntime
from nexus.channels.web.travel.shapes import (
    Model,
    PhotoOut,
    SegmentOut,
    StopOut,
    _booking,
    _photo,
    _stops,
)
from nexus.domain import itinerary
from nexus.domain.bookings import Booking
from nexus.domain.errors import NotFound

# Opened by anyone with the link, signed in or not. What it shows is an allow-list: the
# plan (days, times, places), never money, booking references, notes or who's going.
shared_router = APIRouter(prefix="/api/shared")


class SharedBookingOut(Model):
    kind: str
    title: str
    provider: str | None
    starts: date
    ends: date | None
    segments: list[SegmentOut]
    hotel: str | None
    address: str | None
    check_in: date | None
    check_out: date | None
    day: date | None
    at: str | None
    category: str | None


class SharedTripOut(Model):
    destination: str
    start: date
    end: date
    days: int
    status: str
    days_until: int
    day_number: int | None
    day_labels: dict[date, str]
    stops: list[StopOut]
    photo: PhotoOut | None
    bookings: list[SharedBookingOut]
    # False when the owner hides flights, stays and tickets: `bookings` then holds only
    # their own plans, and `hidden_days` the days a hidden booking starts or ends on
    # (dates alone), so the page can say "Travel day" instead of "Free day".
    show_bookings: bool = True
    hidden_days: list[date] = Field(default_factory=list)


def _shared_booking(b: Booking) -> SharedBookingOut:
    full = _booking(b)
    return SharedBookingOut(
        kind=full.kind,
        title=full.title,
        provider=full.provider,
        starts=full.starts,
        ends=full.ends,
        segments=full.segments,
        hotel=full.hotel,
        address=full.address,
        check_in=full.check_in,
        check_out=full.check_out,
        day=full.day,
        at=full.at,
        category=full.category,
    )


def _check_shared_limit(web: WebRuntime, token: str) -> None:
    if not web.limits.allow("shared", token):
        raise HTTPException(status_code=429, detail="Too many at once. Try again in a minute.")


@shared_router.get("/trips/{token}")
async def shared_trip(token: str, web: Runtime) -> SharedTripOut:
    """A shared trip's plan, for anyone with its link."""
    _check_shared_limit(web, token)
    shared = await trip_cases.open_shared(web.uow(), token)
    trip = shared.trip
    today = web.clock().date()
    photos = await photo_cases.photos_of(web.uow(), [trip]) if not trip.photo_off else {}
    photo = _photo(photos.get(trip.photo_id)) if trip.photo_id else None
    if photo is not None:
        photo = photo.model_copy(update={"url": f"/api/shared/trips/{token}/photo"})
    return SharedTripOut(
        destination=trip.destination,
        start=trip.start,
        end=trip.end,
        days=trip.days,
        status=trip.status(today).value,
        days_until=(trip.start - today).days,
        day_number=trip.day_number(today),
        day_labels=dict(trip.day_labels),
        stops=_stops(trip.stops),
        photo=photo,
        bookings=[_shared_booking(b) for b in _in_order(shared.bookings)],
        show_bookings=shared.show_bookings,
        hidden_days=shared.hidden_days,
    )


def _in_order(bookings: list[Booking]) -> list[Booking]:
    """The scheduled entries day by day, each day as the itinerary has it (rearranged
    by hand, or by time)."""
    scheduled = [b for b in bookings if b.scheduled]
    seen: set[UUID] = set()
    ordered = []
    for day in itinerary.days_of(scheduled):
        for b in itinerary.on_day(scheduled, day):
            if b.id not in seen:  # a flight landing the next day is listed once
                seen.add(b.id)
                ordered.append(b)
    return ordered


@shared_router.get("/trips/{token}/photo")
async def shared_photo(token: str, web: Runtime) -> Response:
    _check_shared_limit(web, token)
    trip = (await trip_cases.open_shared(web.uow(), token)).trip
    found = (
        await photo_cases.photo_file(web.uow(), trip.photo_id)
        if trip.photo_id and not trip.photo_off
        else None
    )
    if found is None:
        raise NotFound("this trip has no photo")
    data, mime = found
    return Response(
        data,
        media_type=mime,
        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )
