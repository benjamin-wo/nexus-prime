"""Owner-only exchange rate watch endpoints and evidence shown on the trip."""

import asyncio
import logging
from datetime import date, datetime

from fastapi import APIRouter
from pydantic import Field

from nexus.application import radar
from nexus.channels.web.security import Auth, Runtime, WebRuntime
from nexus.channels.web.shapes import MoneyOut, money
from nexus.channels.web.travel_common import Model, _open, _today, _uuid
from nexus.domain.money import Money
from nexus.domain.trips import RateWatch

router = APIRouter()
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
