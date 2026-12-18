"""Travel times and directions from Google's Routes API.

``POST https://routes.googleapis.com/directions/v2:computeRoutes`` with two place ids
and a way of travelling. ``route`` asks only for the duration and distance (Google bills
by the fields asked for; driving is asked without live traffic, the cheaper kind).
``directions`` asks public transport for its steps too (the lines, stops and timetable
times), and only for the time and distance when walking or driving. The key goes in a
header, never the URL. Only the two place ids and the time asked about are sent.
"""

import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from nexus.application.routes import Leg, RoutesError
from nexus.domain.directions import (
    MAX_HEADSIGN,
    MAX_LINE,
    MAX_STOP,
    Option,
    Ride,
    Step,
    Walk,
    merge_walks,
    name_of,
    vehicle_name,
)
from nexus.domain.places import place_id
from nexus.domain.routes import Mode

URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
FIELDS = "routes.duration,routes.distanceMeters"
TRANSIT_FIELDS = (
    "routes.duration,routes.distanceMeters,routes.travelAdvisory.transitFare,"
    "routes.legs.steps.travelMode,routes.legs.steps.staticDuration,"
    "routes.legs.steps.transitDetails"
)
_MODES = {Mode.WALK: "WALK", Mode.TRANSIT: "TRANSIT", Mode.DRIVE: "DRIVE"}
_SECONDS = re.compile(r"^(\d{1,7})(?:\.\d+)?s$")
# A day's hop is never this long; anything longer is an answer not worth showing.
MAX_SECONDS = 24 * 3600


class GoogleRoutes:
    def __init__(self, http: httpx.AsyncClient, api_key: str, *, url: str = URL) -> None:
        self._http = http
        self._key = api_key
        self._url = url

    async def route(self, origin: str, destination: str, mode: Mode) -> Leg | None:
        body = self._body(origin, destination, mode)
        return parse_leg(await self._post(body, FIELDS))

    async def directions(
        self,
        origin: str,
        destination: str,
        mode: Mode,
        leave_at: datetime | None = None,
        arrive_by: datetime | None = None,
    ) -> list[Option]:
        """Up to a handful of ways to get there, best first; none when there's no route.
        Times (timezone-aware) only count for public transport: driving is asked without
        traffic, whatever the time."""
        body = self._body(origin, destination, mode)
        if mode is Mode.TRANSIT:
            body["computeAlternativeRoutes"] = True
            if leave_at is not None:
                body["departureTime"] = _rfc3339(leave_at)
            if arrive_by is not None:
                body["arrivalTime"] = _rfc3339(arrive_by)
        data = await self._post(body, TRANSIT_FIELDS if mode is Mode.TRANSIT else FIELDS)
        return parse_options(data, mode)

    def _body(self, origin: str, destination: str, mode: Mode) -> dict[str, Any]:
        start, end = place_id(origin), place_id(destination)
        if start is None or end is None:
            raise RoutesError("not a place id")
        body: dict[str, Any] = {
            "origin": {"placeId": start},
            "destination": {"placeId": end},
            "travelMode": _MODES[mode],
            "languageCode": "en",
            "units": "METRIC",
        }
        if mode is Mode.DRIVE:
            body["routingPreference"] = "TRAFFIC_UNAWARE"
        return body

    async def _post(self, body: dict[str, Any], fields: str) -> Any:
        try:
            response = await self._http.post(
                self._url,
                json=body,
                headers={"X-Goog-Api-Key": self._key, "X-Goog-FieldMask": fields},
                timeout=15.0,
            )
        except httpx.HTTPError as exc:
            raise RoutesError(f"request failed: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise RoutesError(f"HTTP {response.status_code}")
        try:
            return response.json()
        except ValueError as exc:
            raise RoutesError("unexpected response") from exc


def _rfc3339(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_leg(data: Any) -> Leg | None:
    """The first route's duration and distance; None when there's no route."""
    routes = data.get("routes") if isinstance(data, dict) else None
    first = routes[0] if isinstance(routes, list) and routes else None
    if not isinstance(first, dict):
        return None
    match = _SECONDS.match(str(first.get("duration") or ""))
    metres = first.get("distanceMeters", 0)
    if match is None or not isinstance(metres, int) or metres < 0:
        return None
    seconds = int(match.group(1))
    return Leg(seconds, metres) if seconds <= MAX_SECONDS else None


def _seconds(value: object) -> int | None:
    match = _SECONDS.match(str(value or ""))
    return int(match.group(1)) if match else None


def _when(value: object) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return moment.astimezone(UTC) if moment.tzinfo is not None else None


def _count(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _fare(value: object) -> str | None:
    """ "SGD 1.50" from Google's money; None when it has no fare (often an empty object)."""
    if not isinstance(value, dict):
        return None
    currency = str(value.get("currencyCode") or "")
    if not (len(currency) == 3 and currency.isalpha()):
        return None
    try:
        amount = Decimal(str(value.get("units") or 0)) + Decimal(int(value.get("nanos") or 0)) / (
            Decimal(10) ** 9
        )
    except (InvalidOperation, ValueError, TypeError):
        return None
    return f"{currency.upper()} {amount:.2f}" if 0 < amount < 100_000 else None


def _step(raw: Any) -> Step | None:
    """One walk or ride; None for anything else or anything that can't be read."""
    if not isinstance(raw, dict):
        return None
    seconds = _seconds(raw.get("staticDuration"))
    if raw.get("travelMode") == "WALK":
        return Walk(seconds) if seconds is not None else None
    details = raw.get("transitDetails")
    if raw.get("travelMode") != "TRANSIT" or not isinstance(details, dict):
        return None
    stops, line = details.get("stopDetails"), details.get("transitLine")
    if not isinstance(stops, dict) or not isinstance(line, dict):
        return None
    board, alight = stops.get("departureStop"), stops.get("arrivalStop")
    vehicle = line.get("vehicle")
    label = name_of(line.get("nameShort"), MAX_LINE) or name_of(line.get("name"), MAX_LINE)
    start = name_of(board.get("name"), MAX_STOP) if isinstance(board, dict) else None
    end = name_of(alight.get("name"), MAX_STOP) if isinstance(alight, dict) else None
    if not (label and start and end):
        return None
    return Ride(
        vehicle_name(vehicle.get("type") if isinstance(vehicle, dict) else None),
        label,
        name_of(details.get("headsign"), MAX_HEADSIGN),
        start,
        end,
        _count(details.get("stopCount")),
        _when(stops.get("departureTime")),
        _when(stops.get("arrivalTime")),
        seconds or 0,
    )


def _option(raw: Any) -> Option | None:
    if not isinstance(raw, dict):
        return None
    seconds, metres = _seconds(raw.get("duration")), raw.get("distanceMeters", 0)
    if seconds is None or seconds > MAX_SECONDS or _count(metres) is None:
        return None
    legs = raw.get("legs")
    found: list[Step] = []
    for leg in legs if isinstance(legs, list) else []:
        steps = leg.get("steps") if isinstance(leg, dict) else None
        for part in steps if isinstance(steps, list) else []:
            step = _step(part)
            if step is not None:
                found.append(step)
            elif isinstance(part, dict) and part.get("travelMode") == "TRANSIT":
                return None  # a ride that can't be read: without it the directions are wrong
    advisory = raw.get("travelAdvisory")
    fare = _fare(advisory.get("transitFare")) if isinstance(advisory, dict) else None
    return Option(seconds, int(metres), merge_walks(found), fare)


def parse_options(data: Any, mode: Mode) -> list[Option]:
    """The ways to get there, in Google's order. A walk that can't be read is left out;
    a route with a ride that can't be, or with no steps, is dropped. No routes at all is an
    empty list."""
    routes = data.get("routes") if isinstance(data, dict) else None
    options = [o for o in map(_option, routes if isinstance(routes, list) else []) if o]
    return [o for o in options if o.steps] if mode is Mode.TRANSIT else options
