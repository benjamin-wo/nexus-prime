"""Personal Radar. Refresh public evidence by pair, evaluate private targets on read.

A watch is part of the trip. No personal fields ever enter a refresh job, the shared
cache or a provider request. Home never waits on an upstream rate provider.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, DecimalException
from typing import Any
from uuid import UUID

from nexus.application.external_cache import KeptAnswers
from nexus.application.fx import Rate, RateSource, apply
from nexus.application.ports import UnitOfWork
from nexus.domain.errors import InvalidInput, NotFound
from nexus.domain.ledger import User
from nexus.domain.money import Money, minor_units
from nexus.domain.trips import RateWatch, Trip

type UowFactory = Callable[[], UnitOfWork]

SWEEP = "radar.rates"
REFRESH = "radar.rate"
INTERVAL = timedelta(hours=4)
# A Friday publication can still cover a long weekend. Older evidence stays silent.
MAX_AGE = timedelta(days=4)


@dataclass(frozen=True, slots=True)
class Observation:
    cost: Money
    published: date
    checked: datetime
    met: bool


def evaluate(watch: RateWatch, rate: Rate, checked: datetime, now: datetime) -> Observation | None:
    today = now.astimezone(UTC).date()
    if (
        (rate.base, rate.quote) != (watch.amount.currency, watch.ceiling.currency)
        or not rate.value.is_finite()
        or rate.value <= 0
        or not today - MAX_AGE <= rate.effective <= checked.astimezone(UTC).date()
        or not now - 2 * INTERVAL < checked <= now
    ):
        return None
    try:
        cost = apply(watch.amount, rate)
    except (DecimalException, InvalidInput):
        return None
    if not cost.is_positive:
        return None
    return Observation(cost, rate.effective, checked, cost <= watch.ceiling)


async def configure(
    uow: UnitOfWork, user: User, trip_id: UUID, watch: RateWatch | None, today: date
) -> None:
    async with uow:
        trip = await uow.trips.get_trip(user.id, trip_id)
        if trip is None:
            raise NotFound("no trip with that id")
        if watch:
            if trip.currency == user.home_currency or trip.end < today:
                raise InvalidInput("choose an active trip in another currency")
            if (watch.amount.currency, watch.ceiling.currency) != (
                trip.currency,
                user.home_currency,
            ):
                raise InvalidInput("the trip currencies changed, reload the trip")
            for m in (watch.amount, watch.ceiling):
                unit = Decimal(1).scaleb(-minor_units(m.currency))
                if not m.is_positive or m.amount.quantize(unit) != m.amount:
                    raise InvalidInput(
                        f"enter a positive amount in {m.currency} at its usual precision"
                    )
        if not await uow.trips.set_rate_watch(user.id, trip_id, watch, today):
            raise InvalidInput("the trip changed, reload the trip")
        await uow.commit()


async def sweep(uow: UnitOfWork, now: datetime) -> int:
    """One independent refresh per distinct currency pair per interval."""
    count = 0
    slot = int(now.timestamp() // INTERVAL.total_seconds())
    async with uow:
        for base, quote in await uow.trips.watched_pairs(now):
            count += await uow.jobs.enqueue(
                REFRESH,
                {"base": base, "quote": quote},
                dedupe_key=f"{REFRESH}:{base}:{quote}:{slot}",
                run_at=now,
            )
        await uow.commit()
    return count


async def refresh(uow: UowFactory, rates: RateSource, base: str, quote: str, now: datetime) -> None:
    day = now.astimezone(UTC).date()
    rate = await rates.rate(base, quote, day)
    if rate is None or (rate.base, rate.quote) != (base, quote):
        return
    if not rate.value.is_finite() or rate.value <= 0 or not day - MAX_AGE <= rate.effective <= day:
        return
    await KeptAnswers(uow).put(
        REFRESH,
        f"{base}:{quote}",
        {"value": str(rate.value), "date": rate.effective.isoformat(), "checked": now.isoformat()},
        now + 2 * INTERVAL,
        now,
    )


async def observations(
    uow: UowFactory, watches: list[RateWatch], now: datetime
) -> list[Observation | None]:
    pairs = [f"{w.amount.currency}:{w.ceiling.currency}" for w in watches]
    records = await KeptAnswers(uow).many(REFRESH, set(pairs), now)
    return [_read(w, records.get(pair), now) for w, pair in zip(watches, pairs, strict=True)]


def _read(watch: RateWatch, data: Any, now: datetime) -> Observation | None:
    if not isinstance(data, dict):
        return None
    base, quote = watch.amount.currency, watch.ceiling.currency
    try:
        rate = Rate(base, quote, Decimal(data["value"]), date.fromisoformat(data["date"]))
        return evaluate(watch, rate, datetime.fromisoformat(data["checked"]), now)
    except (KeyError, ValueError, TypeError, DecimalException):
        return None


def active(trip: Trip, user: User, today: date) -> RateWatch | None:
    watch = trip.rate_watch
    if trip.end < today or not watch or watch.ceiling.currency != user.home_currency:
        return None
    return watch
