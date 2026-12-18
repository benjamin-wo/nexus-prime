"""Owner-only day and exchange rate watches and the evidence shown on the trip."""

import asyncio
import logging
from datetime import date, datetime, time

from fastapi import APIRouter
from pydantic import Field

from nexus.application import day_radar, radar
from nexus.application.trips import TripView
from nexus.channels.web.security import Auth, Runtime, WebRuntime
from nexus.channels.web.shapes import MoneyOut, money
from nexus.channels.web.travel_common import Model, _open, _today, _uuid
from nexus.domain.bookings import Booking
from nexus.domain.day_radar import HORIZON
from nexus.domain.errors import InvalidInput
from nexus.domain.ledger import User
from nexus.domain.money import Money
from nexus.domain.trips import DayWatch, RateWatch, Trip
from nexus.domain.weather import describe

router = APIRouter(prefix="/api/travel")
log = logging.getLogger(__name__)


class RateWatchOut(Model):
    amount: MoneyOut
    ceiling: MoneyOut
    cost: MoneyOut | None
    published: date | None
    checked: datetime | None
    met: bool


async def watch_out(web: WebRuntime, watch: RateWatch) -> RateWatchOut:
    [result] = await radar.observations(web.uow, [watch], web.clock())
    return RateWatchOut(
        amount=money(watch.amount),
        ceiling=money(watch.ceiling),
        cost=money(result.cost) if result else None,
        published=result.published if result else None,
        checked=result.checked if result else None,
        met=bool(result and result.met),
    )


# --- personal exchange rate watch ---------------------------------------------------------


class RateWatchIn(Model):
    currency: str = Field(pattern="^[A-Z]{3}$")
    home: str = Field(pattern="^[A-Z]{3}$")
    amount: str = Field(pattern=r"^[0-9]{1,15}(?:[.][0-9]{1,4})?$")
    ceiling: str = Field(pattern=r"^[0-9]{1,15}(?:[.][0-9]{1,4})?$")


@router.put("/trips/{trip_id}/rate-watch")
async def set_rate_watch(trip_id: str, body: RateWatchIn, auth: Auth, web: Runtime) -> RateWatchOut:
    await _open(web, auth, trip_id, owner_only=True)
    watch = RateWatch(Money.of(body.amount, body.currency), Money.of(body.ceiling, body.home))
    await radar.configure(web.uow(), auth.user, _uuid(trip_id), watch, _today(auth, web))
    # The watch is durable even when the source is temporarily unavailable.
    try:
        async with asyncio.timeout(4):
            await radar.refresh(web.uow, web.rates, body.currency, body.home, web.clock())
    except Exception:
        log.warning("initial rate watch refresh failed")
    return await watch_out(web, watch)


@router.delete("/trips/{trip_id}/rate-watch", status_code=204)
async def stop_rate_watch(trip_id: str, auth: Auth, web: Runtime) -> None:
    await _open(web, auth, trip_id, owner_only=True)
    await radar.configure(web.uow(), auth.user, _uuid(trip_id), None, _today(auth, web))


class DayWatchIn(Model):
    day: date
    city: str | None = Field(
        default=None, min_length=2, max_length=60, pattern=r"^[\p{L}\p{M} .'-]+$"
    )
    start: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    end: str | None = Field(default=None, pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")


class DayWatchOut(DayWatchIn):
    place: str | None
    checked: datetime | None
    rain: int | None
    condition: str | None
    message: str | None


async def day_watch_out(
    web: WebRuntime, trip: Trip, bookings: list[Booking], zone: str
) -> DayWatchOut | None:
    if not trip.day_watch:
        return None
    rows = await day_radar.inspections(web.uow, [trip], bookings, web.clock(), zone)
    if not rows:
        return None
    _, watch, forecast, signal = rows[0]
    return DayWatchOut(
        day=watch.day,
        city=watch.city,
        start=watch.start.strftime("%H:%M") if watch.start else None,
        end=watch.end.strftime("%H:%M") if watch.end else None,
        place=forecast.place if forecast else None,
        checked=forecast.checked if forecast else None,
        rain=forecast.rain if forecast else None,
        condition=describe(forecast.code) if forecast else None,
        message=signal.text if signal else None,
    )


async def _change_day(trip_id: str, auth: Auth, web: Runtime, watch: DayWatch | None) -> None:
    await _open(web, auth, trip_id, owner_only=True)
    today = _today(auth, web)
    async with web.uow() as tx:
        if not await tx.trips.set_day_watch(auth.user.id, _uuid(trip_id), watch, today):
            raise InvalidInput("Choose today or a future day on this trip.")
        await tx.commit()
    if watch and watch.city and watch.day <= today + HORIZON:
        await day_radar.refresh(web.uow, web.weather, watch.city, web.clock())


@router.put("/trips/{trip_id}/day-watch", status_code=204)
async def set_day_watch(trip_id: str, body: DayWatchIn, auth: Auth, web: Runtime) -> None:
    if (body.start is None) != (body.end is None) or (
        body.start and body.end and body.start >= body.end
    ):
        raise InvalidInput("Enter both family times with the end after the start.")
    await _change_day(
        trip_id,
        auth,
        web,
        DayWatch(
            body.day,
            body.city,
            time.fromisoformat(body.start) if body.start else None,
            time.fromisoformat(body.end) if body.end else None,
        ),
    )


@router.delete("/trips/{trip_id}/day-watch", status_code=204)
async def stop_day_watch(trip_id: str, auth: Auth, web: Runtime) -> None:
    await _change_day(trip_id, auth, web, None)


class WatchDetails(Model):
    rate_watch: RateWatchOut | None = None
    day_watch: DayWatchOut | None = None

    async def load_watches(self, web: WebRuntime, view: TripView, user: User) -> None:
        if watch := radar.active(view.trip, user, view.today):
            self.rate_watch = await watch_out(web, watch)
        self.day_watch = await day_watch_out(web, view.trip, view.bookings, user.timezone)
