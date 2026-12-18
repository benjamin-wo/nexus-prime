"""Where a trip's stops are, so the trip can be drawn as a route.

A stop is a name ("Kyoto"). Its coordinates come from Wikipedia's page summary (Wikidata's,
which is CC0, so keeping them is fine: Google's place coordinates are never stored, their
terms forbid it) and are kept on the stop itself, inside the trip's stops JSON, so there is
nothing to migrate and older trips simply have none.

They are found in the background, never while the person saves: saving the stops queues a
job, and the same job is a scheduled sweep that fills in trips saved before this existed.
A name Wikipedia doesn't know is noted on the stop (``looked``) and asked again after a few
days; one it couldn't answer for is noted too, with a count of failures, and waits a day,
then two, four and seven, so a name that always errors can't hold up the others (trips with
a stop never asked about come first). One request at a time, the
client's own User-Agent and timeouts, and answers kept by name for as long as the process
runs.
"""

import asyncio
import logging
import time
from collections.abc import Callable, Sequence
from datetime import date, datetime

from nexus.application.destination_photos import PhotoSourceError, StopLocator
from nexus.application.ports import UnitOfWork
from nexus.domain.destination_photos import first_place, place_key
from nexus.domain.stops import needs_place
from nexus.domain.trips import Stop, Trip

log = logging.getLogger(__name__)

type UowFactory = Callable[[], UnitOfWork]

STOPS_JOB = "travel.stop_places"
PER_SWEEP = 5  # trips looked at per run
SWEEP_BUDGET_SECONDS = 60.0  # no new trip started after this; the job's limit is 90s
GIVE_UP_AFTER = 3  # Wikipedia failing this many times in a row ends the run
MAX_KEPT = 500  # names remembered

# What was found for a name in a place, or None when Wikipedia has nothing.
_found: dict[tuple[str, str], tuple[float, float] | None] = {}


async def queue_stop_places(uow: UnitOfWork, now: datetime, stops: Sequence[Stop]) -> None:
    """Look up the stops' places soon, when any needs it, inside the caller's transaction;
    one job a minute however many saves."""
    if not any(needs_place(s, now.date()) for s in stops):
        return
    minute = now.replace(second=0, microsecond=0)
    await uow.jobs.enqueue(
        STOPS_JOB, {}, dedupe_key=f"{STOPS_JOB}:soon@{minute.isoformat()}", run_at=now
    )


async def _locate(
    locator: StopLocator, name: str, context: str | None
) -> tuple[float, float] | None:
    key = (place_key(name), place_key(context or ""))
    if key in _found:
        return _found[key]
    point = await locator.locate(name, context)  # a failure isn't kept: asked again later
    if len(_found) >= MAX_KEPT:
        _found.pop(next(iter(_found)))
    _found[key] = point
    return point


def forget_found() -> None:
    """Empties the names remembered (for tests)."""
    _found.clear()


async def sweep(uow: UowFactory, locator: StopLocator, *, now: datetime) -> int:
    """Find places for stops that have none. Returns how many trips were looked at."""
    today = now.date()
    async with uow() as tx:
        due = await tx.trips.trips_needing_stop_places(today, limit=PER_SWEEP)
    started = time.monotonic()
    done = failures = 0
    for trip in due:
        if time.monotonic() - started > SWEEP_BUDGET_SECONDS:
            break
        failed = await _one(uow, locator, trip, today)
        failures = failures + failed if failed else 0
        done += 1
        if failures >= GIVE_UP_AFTER:
            log.warning("stop places: Wikipedia kept failing; stopping this run")
            break
    return done


async def _one(uow: UowFactory, locator: StopLocator, trip: Trip, today: date) -> int:
    """Looks up one trip's stops and saves what was found. Returns how many lookups
    failed (Wikipedia couldn't be asked)."""
    context = first_place(trip.destination)
    found: dict[str, tuple[float, float] | None] = {}
    failed_keys: set[str] = set()
    failed = 0
    try:
        async with asyncio.timeout(SWEEP_BUDGET_SECONDS):
            for stop in trip.stops:
                key = place_key(stop.name)
                if not needs_place(stop, today) or key in found or not key:
                    continue
                try:
                    found[key] = await _locate(locator, stop.name, context)
                except PhotoSourceError as exc:
                    # Noted on the stop, so it waits (longer each time) and can't hold up others.
                    log.warning("a stop's place couldn't be found right now: %s", exc)
                    failed_keys.add(key)
                    failed += 1
    except TimeoutError:
        log.warning("looking up a trip's stops took too long")
    if not found and not failed_keys:
        return failed
    async with uow() as tx:
        # Whatever the person changed meanwhile wins; only stops still without a place
        # (by name) get one.
        current = await tx.trips.lock_stops(trip.id)
        if current is None:
            return failed
        merged = tuple(_with(s, found, failed_keys, today) for s in current)
        if merged != current:
            await tx.trips.save_stops(trip.id, merged)
        await tx.commit()
    return failed


def _with(
    stop: Stop, found: dict[str, tuple[float, float] | None], failed: set[str], today: date
) -> Stop:
    key = place_key(stop.name)
    if stop.lat is not None and stop.lon is not None:
        return stop
    if key in failed:
        return Stop(stop.name, stop.start, stop.end, looked=today, failed=stop.failed + 1)
    if key not in found:
        return stop
    point = found[key]
    if point is None:
        return Stop(stop.name, stop.start, stop.end, looked=today)
    return Stop(stop.name, stop.start, stop.end, point[0], point[1])
