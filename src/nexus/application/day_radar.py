"""Check public city forecasts separately from the private day a traveler cares about."""

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from nexus.application.external_cache import KeptAnswers
from nexus.application.ports import UnitOfWork
from nexus.application.weather import Weather
from nexus.domain.bookings import Booking
from nexus.domain.day_radar import HORIZON, Forecast, Signal, decide
from nexus.domain.trips import DayWatch, Trip

type Factory = Callable[[], UnitOfWork]
SWEEP = "radar.forecasts"
KIND = "radar.weather"
INTERVAL = timedelta(hours=2)
MAX_AGE = timedelta(hours=4)
log = logging.getLogger(__name__)


async def refresh(uow: Factory, weather: Weather | None, city: str, now: datetime) -> None:
    if weather is None:
        return
    try:
        async with asyncio.timeout(8):
            forecast = await weather.next_days(city, now)
        if not forecast:
            return
        place = forecast.place
        record = {
            "place": ", ".join(p for p in (place.name, place.country) if p),
            "checked": now.isoformat(),
            "days": {d.day.isoformat(): {"rain": d.rain, "code": d.code} for d in forecast.days},
        }
        await KeptAnswers(uow).put(KIND, city.casefold(), record, now + MAX_AGE, now)
    except Exception:
        log.warning("forecast unavailable for a day watch")


async def sweep(uow: Factory, weather: Weather | None, now: datetime) -> None:
    if weather is None:
        return
    async with uow() as tx:
        cities = await tx.trips.watched_cities(now)
    gate = asyncio.Semaphore(4)

    async def one(city: str) -> None:
        async with gate:
            await refresh(uow, weather, city, now)

    await asyncio.gather(*(one(city) for city in cities))


def evidence(data: Any, watch: DayWatch, now: datetime) -> Forecast | None:
    if not data or not watch.city:
        return None
    try:
        checked = datetime.fromisoformat(data["checked"])
        day = data["days"][watch.day.isoformat()]
        rain, code = day["rain"], day["code"]
        place = data["place"]
        if (
            not now - MAX_AGE < checked <= now
            or not isinstance(place, str)
            or not place
            or (rain is not None and (type(rain) is not int or not 0 <= rain <= 100))
            or (code is not None and type(code) is not int)
        ):
            return None
        return Forecast(place, checked, rain, code)
    except (KeyError, TypeError, ValueError):
        return None


async def inspections(
    uow: Factory, trips: list[Trip], bookings: list[Booking], now: datetime, zone: str
) -> list[tuple[Trip, DayWatch, Forecast | None, Signal | None]]:
    local = now.astimezone(ZoneInfo(zone)).replace(tzinfo=None)
    active = [
        (t, w) for t in trips if (w := t.day_watch) and max(t.start, local.date()) <= w.day <= t.end
    ]
    cities = {w.city.casefold() for _, w in active if w.city and w.day <= local.date() + HORIZON}
    data = await KeptAnswers(uow).many(KIND, cities, now)
    results = []
    for trip, watch in active:
        forecast = evidence(data.get((watch.city or "").casefold()), watch, now)
        signal = decide(watch, [b for b in bookings if b.trip_id == trip.id], forecast, local)
        results.append((trip, watch, forecast, signal))
    return results
