"""Google Maps in the evals: canned places and routes, so the get_directions tool works
offline, for free and the same every time (the real ones are billed per call).

A few made-up lookups in Singapore and Tokyo. Singapore has two ways to get from Bishan to
Bedok Reservoir (a train then bus 65, or bus 58); Tokyo has no public transport route, as
Google really answers there. Anything else is not found."""

from collections.abc import Callable
from datetime import datetime, timedelta

from nexus.application.places import Places, PlacesError
from nexus.application.routes import Leg, Routes
from nexus.domain.directions import Option, Ride, Walk
from nexus.domain.places import Circle, Place, Point
from nexus.domain.routes import Mode
from nexus.evals import seed

SHIBUYA = "evalPlaceShibuyaStn"
TOKYO_TOWER = "evalPlaceTokyoTower"
BUS = "65"
OTHER_BUS = "58"

_PLACES: dict[str, Place] = {
    "bishan": Place(
        "evalPlaceBishanMrt",
        "Bishan MRT Station",
        "200 Bishan Rd, Singapore",
        "Subway station",
        location=Point(1.3510, 103.8485),
    ),
    "bedok reservoir": Place(
        "evalPlaceBedokRes",
        "Bedok Reservoir Park",
        "Bedok Reservoir Rd, Singapore",
        "Park",
        location=Point(1.3430, 103.9320),
    ),
    "orchard": Place(
        "evalPlaceOrchardMrt",
        "Orchard MRT Station",
        "438 Orchard Rd, Singapore",
        "Subway station",
        location=Point(1.3040, 103.8320),
    ),
    "shibuya": Place(
        SHIBUYA,
        "Shibuya Station",
        "Shibuya City, Tokyo",
        "Train station",
        location=Point(35.6580, 139.7016),
    ),
    "tokyo tower": Place(
        TOKYO_TOWER,
        "Tokyo Tower",
        "4 Chome-2-8 Shibakoen, Minato City, Tokyo",
        "Tourist attraction",
        location=Point(35.6586, 139.7454),
    ),
}


class CannedPlaceSource:
    """Finds the made-up places above by a word of the query; remembers the queries."""

    def __init__(self) -> None:
        self.queries: list[str] = []

    async def search(self, query: str, *, limit: int, near: Circle | None = None) -> list[Place]:
        self.queries.append(query)
        wanted = query.casefold()
        return [p for word, p in _PLACES.items() if word in wanted][:limit]

    async def details(self, place_id: str) -> Place | None:
        return next((p for p in _PLACES.values() if p.id == place_id), None)

    async def photo(self, name: str) -> tuple[bytes, str]:
        raise PlacesError("no photos in the evals")


class CannedRouteSource:
    """The made-up ways to get between those places; remembers what was asked."""

    def __init__(self, now: datetime = seed.NOW) -> None:
        self._now = now
        self.asked: list[tuple[str, str, Mode]] = []

    async def route(self, origin: str, destination: str, mode: Mode) -> Leg | None:
        self.asked.append((origin, destination, mode))
        return Leg(1800, 8000)

    async def directions(
        self,
        origin: str,
        destination: str,
        mode: Mode,
        leave_at: datetime | None = None,
        arrive_by: datetime | None = None,
    ) -> list[Option]:
        self.asked.append((origin, destination, mode))
        if TOKYO_TOWER in (origin, destination) and mode is Mode.TRANSIT:
            return []  # Google has no timetable data for Japan
        if mode is not Mode.TRANSIT:
            return [Option(1500, 6200)]
        first = (leave_at or self._now) + timedelta(minutes=6)
        train = Ride(
            "subway",
            "CC",
            "HarbourFront",
            "Bishan",
            "MacPherson",
            5,
            first,
            first + timedelta(minutes=9),
            540,
        )
        bus = first + timedelta(minutes=16)
        return [
            Option(
                2411,
                9800,
                (
                    Walk(120),
                    train,
                    Walk(180),
                    Ride(
                        "bus",
                        BUS,
                        "Bedok Interchange",
                        "MacPherson Stn Exit A",
                        "Opp Blk 716",
                        14,
                        bus,
                        bus + timedelta(minutes=22),
                        1320,
                    ),
                ),
            ),
            Option(
                3266,
                11200,
                (
                    Walk(240),
                    Ride(
                        "bus",
                        OTHER_BUS,
                        "Bedok Industrial Park C",
                        "Opp Bishan Stn",
                        "Opp Bedok Ind Pk C",
                        29,
                        first,
                        first + timedelta(minutes=48),
                        2880,
                    ),
                ),
            ),
        ]


def canned_maps(clock: Callable[[], datetime], now: datetime = seed.NOW) -> tuple[Places, Routes]:
    """Places and routes over the canned sources, on the eval's clock."""
    return Places(CannedPlaceSource(), clock=clock), Routes(CannedRouteSource(now), clock=clock)
