"""Trip stops with their coordinates (application/stop_places.py): how a stop is kept in
the trip's ``stops`` JSON, and the queries behind the background lookup."""

from datetime import date, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, func, literal_column, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.domain.stops import wait_days
from nexus.domain.trips import Stop, Trip
from nexus.infra.db.tables import not_demo, trips


def _degrees(value: Any, limit: float) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if abs(value) <= limit else None


def stop_from_json(r: dict[str, Any]) -> Stop:
    """A stop from its JSON; one without coordinates (saved before they were looked up,
    or not found) has none."""
    lat, lon = _degrees(r.get("lat"), 90), _degrees(r.get("lon"), 180)
    if lat is None or lon is None:
        lat = lon = None
    looked, failed = r.get("looked"), r.get("failed")
    return Stop(
        r["name"],
        date.fromisoformat(r["start"]),
        date.fromisoformat(r["end"]),
        lat,
        lon,
        date.fromisoformat(looked) if isinstance(looked, str) else None,
        failed if isinstance(failed, int) and not isinstance(failed, bool) and failed > 0 else 0,
    )


def stop_json(s: Stop) -> dict[str, Any]:
    row: dict[str, Any] = {"name": s.name, "start": s.start.isoformat(), "end": s.end.isoformat()}
    if s.lat is not None and s.lon is not None:
        row["lat"], row["lon"] = s.lat, s.lon
    elif s.looked is not None:
        row["looked"] = s.looked.isoformat()
        if s.failed > 0:
            row["failed"] = s.failed
    return row


class StopPlaceQueries:
    _db: AsyncConnection

    async def trips_needing_stop_places(self, today: date, *, limit: int) -> list[Trip]:
        """Trips with a stop that has no coordinates and is due another look (see
        ``wait_days``), across users. Trips with a stop never asked about come first, so
        names that keep failing can't hold up the rest; then the soonest. Public-demo
        accounts are left out."""
        new = "!exists(@.lat) && !exists(@.looked)"

        def before(failed: int) -> str:
            # Due again: looked at on or before this day.
            return f'@.looked <= "{(today - timedelta(days=wait_days(failed))).isoformat()}"'

        # Dates we made, and counts from the same function the stops use: safe inside the path.
        waits = [f"(@.failed == {n} && {before(n)})" for n in range(1, 4)]
        waits += [f"(@.failed >= 4 && {before(4)})", f"(!exists(@.failed) && {before(0)})"]
        due = f"!exists(@.lat) && (!exists(@.looked) || {' || '.join(waits)})"

        def jsonpath(test: str) -> ColumnElement[Any]:
            return func.jsonb_path_exists(
                trips.c.stops, literal_column(f"'$[*] ? ({test})'::jsonpath")
            )

        from nexus.infra.db.trip_rows import trip_from_row as _trip

        rows = await self._db.execute(
            select(trips)
            .where(jsonpath(due), not_demo(trips.c.user_id))
            .order_by(jsonpath(new).desc(), trips.c.start_on, trips.c.id)
            .limit(limit)
        )
        return [_trip(r) for r in rows]

    async def lock_stops(self, trip_id: UUID) -> tuple[Stop, ...] | None:
        """The trip's stops, held until the transaction ends so a lookup's result and a
        person's edit don't overwrite each other; None when the trip is gone."""
        row = (
            await self._db.execute(
                select(trips.c.stops).where(trips.c.id == trip_id).with_for_update()
            )
        ).first()
        return None if row is None else tuple(stop_from_json(r) for r in (row.stops or []))

    async def save_stops(self, trip_id: UUID, stops: tuple[Stop, ...]) -> None:
        """Only the stops; the trip isn't marked as edited."""
        await self._db.execute(
            update(trips).where(trips.c.id == trip_id).values(stops=[stop_json(s) for s in stops])
        )
