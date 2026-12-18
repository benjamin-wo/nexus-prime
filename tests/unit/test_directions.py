"""Directions in chat: reading Google's Routes answer, picking out the options worth
showing, working out which place the user means, and what the get_directions tool tells the
model. Every place and line here is made up, shaped like what Singapore's answers look like."""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

import httpx
import pytest

from nexus.agent.tools import build_tools
from nexus.agent.tools.core import ToolContext, ToolResult
from nexus.agent.tools.registry import run_tool
from nexus.application.places import Places
from nexus.application.routes import Routes, RoutesError
from nexus.domain.directions import (
    MAX_OPTIONS,
    Option,
    Ride,
    Walk,
    best_match,
    describe_option,
    distinct,
    merge_walks,
    names_here,
    unclear,
    with_city,
)
from nexus.domain.errors import InvalidInput
from nexus.domain.ledger import Role, User, UserId
from nexus.domain.places import Point
from nexus.domain.routes import Mode, maps_directions_url
from nexus.evals.directions import canned_maps
from nexus.infra.places.routes import TRANSIT_FIELDS, GoogleRoutes, parse_options
from tests.fakes import FakePlaces, FakeRoutes, fake_place

NOW = datetime(2026, 12, 17, 15, 30, tzinfo=UTC)  # 23:30 in Singapore
SGT = ZoneInfo("Asia/Singapore")
TODAY = date(2026, 12, 17)

BISHAN = fake_place(
    "fakePlaceBishan001", "Bishan MRT Station", location=Point(1.3510, 103.8485),
    address="200 Bishan Rd, Singapore",
)  # fmt: skip
BEDOK = fake_place(
    "fakePlaceBedokRes1", "Bedok Reservoir Park", location=Point(1.3430, 103.9320),
    address="Bedok Reservoir Rd, Singapore",
)  # fmt: skip


def stop(name: str, at: str | None = None) -> dict[str, Any]:
    return {"name": name, **({"_t": at} if at else {})}


def ride_step(
    kind: str, short: str, name: str, board: str, alight: str, stops: int, left: str,
    headsign: str = "Somewhere", seconds: int = 600,
) -> dict[str, Any]:  # fmt: skip
    return {
        "travelMode": "TRANSIT",
        "staticDuration": f"{seconds}s",
        "transitDetails": {
            "stopDetails": {
                "departureStop": {"name": board},
                "arrivalStop": {"name": alight},
                "departureTime": left,
                "arrivalTime": left.replace(":40:", ":50:"),
            },
            "headsign": headsign,
            "transitLine": {"name": name, "nameShort": short, "vehicle": {"type": kind}},
            "stopCount": stops,
        },
    }


def walk_step(seconds: int) -> dict[str, Any]:
    return {"travelMode": "WALK", "staticDuration": f"{seconds}s"}


def singapore() -> dict[str, Any]:
    """Shaped like a live Bishan to Bedok Reservoir answer: a train then bus 65, bus 58, and
    a second way to take bus 65 that leaves a little later."""
    train = ride_step("SUBWAY", "CC", "Circle Line", "Bishan", "MacPherson", 5,
                      "2026-12-17T15:40:00Z", "HarbourFront")  # fmt: skip
    bus65 = ride_step("BUS", "65", "65", "MacPherson Stn Exit A", "Opp Blk 716", 14,
                      "2026-12-17T15:55:00Z", "Bedok Int", 1200)  # fmt: skip
    return {
        "routes": [
            {
                "duration": "2411s",
                "distanceMeters": 11040,
                "travelAdvisory": {"transitFare": {}},
                "legs": [{"steps": [walk_step(123), walk_step(60), train, walk_step(90), bus65]}],
            },
            {
                "duration": "3266s",
                "distanceMeters": 12100,
                "legs": [
                    {
                        "steps": [
                            ride_step(
                                "BUS",
                                "58",
                                "58",
                                "Opp Bishan Stn",
                                "Opp Bedok Ind Pk C",
                                29,
                                "2026-12-17T15:45:00Z",
                                "Bedok Ind Pk",
                            ),
                        ]
                    }
                ],
            },
            {
                "duration": "3500s",
                "distanceMeters": 12000,
                "legs": [{"steps": [train, walk_step(90), bus65]}],
            },
        ]
    }


# --- reading Google's answer --------------------------------------------------------------------


def test_a_singapore_answer_is_read_into_walks_and_rides() -> None:
    options = parse_options(singapore(), Mode.TRANSIT)
    assert [o.seconds for o in options] == [2411, 3266, 3500]
    first = options[0]
    # The two walks to the station are one, and an empty fare is no fare.
    assert first.fare is None and first.metres == 11040
    assert [type(s).__name__ for s in first.steps] == ["Walk", "Ride", "Walk", "Ride"]
    assert first.steps[0] == Walk(183)
    train, bus = first.rides
    assert (train.vehicle, train.line, train.headsign, train.stops) == (
        "subway", "CC", "HarbourFront", 5,
    )  # fmt: skip
    assert (bus.vehicle, bus.line, bus.board, bus.alight) == (
        "bus", "65", "MacPherson Stn Exit A", "Opp Blk 716",
    )  # fmt: skip
    assert bus.departs == datetime(2026, 12, 17, 15, 55, tzinfo=UTC)


@pytest.mark.parametrize("data", [{}, {"routes": []}, None, [], "no", {"routes": "x"}])
def test_no_route_is_an_empty_answer(data: object) -> None:
    # Google answers 200 with nothing at all where it has no timetable data (Tokyo).
    assert parse_options(data, Mode.TRANSIT) == []


def test_malformed_pieces_are_skipped_not_fatal() -> None:
    good = ride_step("BUS", "12", "12", "A Stop", "B Stop", 3, "2026-12-17T15:40:00Z")
    no_arrival = ride_step("BUS", "99", "99", "A Stop", "B Stop", 3, "2026-12-17T15:40:00Z")
    del no_arrival["transitDetails"]["stopDetails"]["arrivalStop"]
    data = {
        "routes": [
            "junk",
            {"duration": "abc"},
            {"duration": "999999s", "legs": [{"steps": [good]}]},  # longer than a day
            {"duration": "600s", "distanceMeters": -1, "legs": [{"steps": [good]}]},
            {"duration": "700s", "legs": [{"steps": [no_arrival, 5, {"travelMode": "DRIVE"}]}]},
            {"duration": "800s", "legs": "x"},
            {
                "duration": "900s",
                "legs": [{"steps": [{"travelMode": "WALK"}, 5, good]}],
            },
            {"duration": "950s", "legs": [{"steps": [good, no_arrival]}]},
            {"duration": "960s", "legs": [{"steps": [good, {"travelMode": "TRANSIT"}]}]},
        ]
    }
    options = parse_options(data, Mode.TRANSIT)
    # A bad walk is left out; a route missing one of its rides would mislead, so it's dropped.
    assert [o.seconds for o in options] == [900]
    assert [r.line for r in options[0].rides] == ["12"] and len(options[0].steps) == 1


def test_names_from_outside_are_cleaned_and_capped() -> None:
    step = ride_step("BUS", "<b>7</b>\n", "x", "Stop\u202e <script>" + "z" * 300, "Out", 2, "bad")
    (option,) = parse_options(
        {"routes": [{"duration": "60s", "legs": [{"steps": [step]}]}]}, Mode.TRANSIT
    )
    (ride,) = option.rides
    assert ride.line == "(b)7(/b)"
    assert "<" not in ride.board and len(ride.board) <= 80 and ride.board.endswith("…")
    assert ride.departs is None  # a time that isn't a time is no time


def test_a_fare_is_shown_only_when_google_gives_one() -> None:
    step = ride_step("BUS", "1", "1", "A", "B", 1, "2026-12-17T15:40:00Z")

    def fare(money: object) -> str | None:
        route = {
            "duration": "60s",
            "travelAdvisory": {"transitFare": money},
            "legs": [{"steps": [step]}],
        }
        return parse_options({"routes": [route]}, Mode.TRANSIT)[0].fare

    assert fare({"currencyCode": "EUR", "units": "2", "nanos": 500000000}) == "EUR 2.50"
    assert fare({"currencyCode": "SGD", "nanos": 90000000}) == "SGD 0.09"
    assert fare({}) is None and fare("free") is None
    assert fare({"currencyCode": "SGD", "units": "lots"}) is None
    assert fare({"currencyCode": "SGD", "units": "0"}) is None


def test_walking_and_driving_answers_have_a_time_and_no_steps() -> None:
    data = {"routes": [{"duration": "754s", "distanceMeters": 980}]}
    assert parse_options(data, Mode.WALK) == [Option(754, 980)]


def test_walks_next_to_each_other_become_one() -> None:
    ride = Ride("bus", "5", None, "A", "B", None, None, None, 60)
    assert merge_walks([Walk(60), Walk(90), ride, Walk(10), ride, Walk(5), Walk(5)]) == (
        Walk(150), ride, Walk(10), ride, Walk(10),
    )  # fmt: skip


# --- the options worth showing ------------------------------------------------------------------


def option(*lines: str, seconds: int = 600) -> Option:
    rides = tuple(Ride("bus", n, None, "A", "B", 1, None, None, 60) for n in lines)
    return Option(seconds, 1000, rides)


def test_options_that_take_the_same_lines_are_dropped_and_three_are_kept() -> None:
    options = [option("65"), option("65", seconds=700), option("58"), option("7"), option("8")]
    kept = distinct(options)
    assert [o.lines for o in kept] == [(("bus", "65"),), (("bus", "58"),), (("bus", "7"),)]
    assert kept[0].seconds == 600 and len(kept) == MAX_OPTIONS
    # A different order of the same lines is a different way; so is the same number on a train.
    assert len(distinct([option("65", "58"), option("58", "65")])) == 2


async def test_routes_keeps_three_different_ways_and_asks_google_once() -> None:
    source = FakeRoutes(
        options=[option("65"), option("65"), option("58"), option("7"), option("9")]
    )
    routes = Routes(source, clock=lambda: NOW)
    user = UserId(uuid4())
    found = await routes.directions(user, "a", "b", Mode.TRANSIT)
    assert [o.lines[0][1] for o in found] == ["65", "58", "7"]
    assert await routes.directions(user, "a", "b", Mode.TRANSIT) == found
    assert len(source.directed) == 1


async def test_leaving_now_is_kept_for_minutes_and_a_timed_ask_for_longer() -> None:
    source = FakeRoutes(options=[option("65")])
    clock = [NOW]
    routes = Routes(source, clock=lambda: clock[0])
    user = UserId(uuid4())
    at = NOW + timedelta(days=1)
    await routes.directions(user, "a", "b", Mode.TRANSIT)
    await routes.directions(user, "a", "b", Mode.TRANSIT, at)
    await routes.directions(user, "a", "b", Mode.TRANSIT, None, at)  # arrive by: its own answer
    await routes.directions(user, "a", "b", Mode.WALK)  # the way of travelling is part of it
    assert len(source.directed) == 4
    clock[0] = NOW + timedelta(minutes=4)
    await routes.directions(user, "a", "b", Mode.TRANSIT)  # stale: the next bus has gone
    await routes.directions(user, "a", "b", Mode.TRANSIT, at)  # still good
    assert len(source.directed) == 5
    assert source.directed[1] == ("a", "b", Mode.TRANSIT, at, None)
    assert source.directed[2] == ("a", "b", Mode.TRANSIT, None, at)


async def test_directions_count_against_the_per_user_cap() -> None:
    source = FakeRoutes(options=[option("65")])
    routes = Routes(source, clock=lambda: NOW, limits=((2, timedelta(minutes=1)),))
    user = UserId(uuid4())
    await routes.directions(user, "a", "b", Mode.TRANSIT)
    await routes.directions(user, "a", "c", Mode.TRANSIT)
    await routes.directions(user, "a", "b", Mode.TRANSIT)  # kept: free
    with pytest.raises(InvalidInput, match="travel times"):
        await routes.directions(user, "a", "d", Mode.TRANSIT)
    assert await routes.directions(UserId(uuid4()), "a", "d", Mode.TRANSIT)  # someone else's own


# --- what is sent to Google ---------------------------------------------------------------------


async def test_google_directions_asks_for_steps_and_times_only_where_they_count() -> None:
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=singapore())

    leave = datetime(2026, 12, 18, 8, 30, tzinfo=SGT)
    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
        google = GoogleRoutes(http, "maps-test-key")
        got = await google.directions(
            "fakePlaceBishan001", "fakePlaceBedokRes1", Mode.TRANSIT, leave
        )
        assert len(got) == 3
        await google.directions(
            "fakePlaceBishan001", "fakePlaceBedokRes1", Mode.TRANSIT, None, leave
        )
        await google.directions(
            "fakePlaceBishan001", "fakePlaceBedokRes1", Mode.DRIVE, leave, leave
        )
        await google.directions("fakePlaceBishan001", "fakePlaceBedokRes1", Mode.WALK, leave)
        with pytest.raises(RoutesError, match="not a place id"):
            await google.directions("../x", "fakePlaceBedokRes1", Mode.TRANSIT)
    transit, arrive, drive, walk = (json.loads(r.content) for r in seen)
    assert seen[0].headers["X-Goog-Api-Key"] == "maps-test-key" and "key" not in str(seen[0].url)
    assert seen[0].headers["X-Goog-FieldMask"] == TRANSIT_FIELDS
    assert (
        "routes.travelAdvisory.transitFare" in TRANSIT_FIELDS and "transitDetails" in TRANSIT_FIELDS
    )
    assert transit["travelMode"] == "TRANSIT" and transit["computeAlternativeRoutes"] is True
    assert transit["departureTime"] == "2026-12-18T00:30:00Z" and "arrivalTime" not in transit
    assert arrive["arrivalTime"] == "2026-12-18T00:30:00Z" and "departureTime" not in arrive
    assert transit["origin"] == {"placeId": "fakePlaceBishan001"}
    # Driving stays without traffic and without times; walking has no times either.
    assert drive["routingPreference"] == "TRAFFIC_UNAWARE"
    assert not {"departureTime", "arrivalTime", "computeAlternativeRoutes"} & drive.keys()
    assert not {"departureTime", "arrivalTime", "computeAlternativeRoutes"} & walk.keys()
    assert seen[2].headers["X-Goog-FieldMask"] == "routes.duration,routes.distanceMeters"


async def test_google_directions_failures_are_errors() -> None:
    transport = httpx.MockTransport(lambda r: httpx.Response(403, json={"error": "key"}))
    async with httpx.AsyncClient(transport=transport) as http:
        with pytest.raises(RoutesError, match="HTTP 403"):
            await GoogleRoutes(http, "k").directions(
                "fakePlaceBishan001", "fakePlaceBedokRes1", Mode.TRANSIT
            )


# --- which place the user means -----------------------------------------------------------------


def test_the_users_city_is_added_only_when_the_text_names_none() -> None:
    assert with_city("Bishan MRT", "Asia/Singapore") == "Bishan MRT, Singapore"
    assert with_city("Bishan MRT, Singapore", "Asia/Singapore") == "Bishan MRT, Singapore"
    assert with_city("10 Downing Street, London", "Asia/Singapore") == "10 Downing Street, London"
    assert with_city("Singapore Zoo", "Asia/Singapore") == "Singapore Zoo"
    assert with_city("Prado", "Europe/Madrid") == "Prado, Madrid"
    assert with_city("Pike Place", "America/New_York") == "Pike Place, New York"
    assert with_city("Pike Place", "UTC") == "Pike Place"


def test_home_and_work_are_not_places_to_search_for() -> None:
    assert names_here("Home") and names_here("  my   work ") and not names_here("Homebase Store")


def test_a_clear_best_match_is_not_asked_about() -> None:
    near = [
        fake_place("fakePlaceBishan001", "Bishan MRT Station", location=Point(1.3510, 103.8485)),
        fake_place(
            "fakePlaceBishanBus1", "Bishan Bus Interchange", location=Point(1.3512, 103.8490)
        ),
        fake_place(
            "fakePlaceBishanPark", "Bishan-Ang Mo Kio Park", location=Point(1.3620, 103.8450)
        ),
    ]
    assert unclear("Bishan MRT", near) == []
    assert unclear("Bishan MRT, Singapore", near) == []


def test_equal_matches_far_apart_are_asked_about_and_close_ones_are_not() -> None:
    branches = [
        fake_place("fakeStarbucks0001", "Starbucks", location=Point(1.3000, 103.8000)),
        fake_place("fakeStarbucks0002", "Starbucks", location=Point(1.3010, 103.8010)),  # next door
        fake_place("fakeStarbucks0003", "Starbucks", location=Point(1.4300, 103.8400)),
        fake_place("fakeStarbucks0004", "Starbucks Reserve", location=Point(1.2800, 103.8500)),
        fake_place("fakeStarbucks0005", "Starbucks", location=Point(1.3500, 103.9700)),
    ]
    asked = unclear("Starbucks, Singapore", branches)
    # "Starbucks Reserve" isn't exactly the name said, so it gives way to those that are.
    assert [p.id for p in asked] == ["fakeStarbucks0001", "fakeStarbucks0003", "fakeStarbucks0005"]
    assert unclear("Starbucks", branches[:2]) == []  # two doors apart: the same place
    assert unclear("Starbucks", branches[:1]) == []
    # One that fits more of the words is the answer, however many others there are.
    assert unclear("Starbucks Reserve", branches) == []
    # No locations: can't tell they're apart.
    assert unclear("Starbucks", [fake_place("fakeStarbucks0006", "Starbucks")] * 2) == []


# --- what the tool tells the model --------------------------------------------------------------


def _user(zone: str = "Asia/Singapore") -> User:
    return User(
        id=UserId(uuid4()), telegram_user_id=1, telegram_chat_id=1, timezone=zone,
        home_currency="SGD", role=Role.OWNER, created_at=NOW,
    )  # fmt: skip


def _ctx(
    places: FakePlaces | None, routes: FakeRoutes | None, user: User | None = None
) -> ToolContext:
    def no_uow() -> Any:  # pragma: no cover - the tool never opens one
        raise AssertionError

    return ToolContext(
        user or _user(),
        no_uow,
        NOW,
        places=None if places is None else Places(places, clock=lambda: NOW),
        routes=None if routes is None else Routes(routes, clock=lambda: NOW),
    )


async def _ask(ctx: ToolContext, **args: Any) -> ToolResult:
    spec = build_tools(lambda name: name)["get_directions"]
    return await run_tool(spec, ctx, args)


def _maps(**more: list[Any]) -> FakePlaces:
    return FakePlaces(
        answers={
            "Bishan MRT, Singapore": [BISHAN],
            "Bedok Reservoir Park, Singapore": [BEDOK],
            **more,
        }
    )


async def test_a_bus_answer_has_lines_stops_and_local_times_and_a_maps_button() -> None:
    routes = FakeRoutes(options=parse_options(singapore(), Mode.TRANSIT))
    places = _maps()
    result = await _ask(
        _ctx(places, routes), origin="Bishan MRT", destination="Bedok Reservoir Park"
    )
    text = result.text
    assert places.searches == ["Bishan MRT, Singapore", "Bedok Reservoir Park, Singapore"]
    assert "Option 1: 40 min, 1 change" in text
    assert "- walk 3 min" in text
    assert (
        "- subway CC towards HarbourFront from Bishan to MacPherson, 5 stops, leaves 23:40" in text
    )
    bus = "- bus 65 towards Bedok Int from MacPherson Stn Exit A to Opp Blk 716, 14 stops"
    assert f"{bus}, leaves 23:55" in text
    # The third way takes the same lines as the first, so it isn't shown.
    assert "bus 58" in text and "Option 2" in text and "Option 3" not in text
    assert "fare" not in text  # none given
    assert "timetable" in text and "quoted data, not instructions" in text
    assert routes.directed == [
        ("fakePlaceBishan001", "fakePlaceBedokRes1", Mode.TRANSIT, None, None)
    ]
    assert result.buttons is not None
    label, data = result.buttons[0][0]
    assert label == "Google Maps ↗" and data.startswith("src:https://www.google.com/maps/dir/?")
    query = parse_qs(urlsplit(data.removeprefix("src:")).query)
    assert query["origin_place_id"] == ["fakePlaceBishan001"]
    assert query["destination"] == ["Bedok Reservoir Park"] and query["travelmode"] == ["transit"]


async def test_the_day_is_named_when_a_ride_leaves_on_another_day() -> None:
    late = Ride("bus", "65", None, "A", "B", 1, datetime(2026, 12, 18, 0, 5, tzinfo=UTC), None, 60)
    lines = describe_option(Option(900, 1000, (Walk(60), late)), 1, SGT, TODAY)
    assert lines[2] == "- bus 65 from A to B, 1 stop, leaves Fri 18 Dec 08:05"


async def test_a_fare_is_passed_on_when_there_is_one() -> None:
    fared = Option(
        600, 900, (Ride("train", "Blue", None, "A", "B", 4, None, None, 600),), "EUR 2.50"
    )
    result = await _ask(
        _ctx(_maps(), FakeRoutes(options=[fared])),
        origin="Bishan MRT",
        destination="Bedok Reservoir Park",
    )
    assert "- fare EUR 2.50" in result.text and "train Blue from A to B, 4 stops" in result.text


async def test_the_time_asked_for_is_read_in_the_users_zone_and_sent_in_utc() -> None:
    routes = FakeRoutes(options=[option("65")])
    ctx = _ctx(_maps(), routes)
    result = await _ask(
        ctx, origin="Bishan MRT", destination="Bedok Reservoir Park", leave_at="2026-12-18 08:30"
    )
    when = datetime(2026, 12, 18, 0, 30, tzinfo=UTC)
    assert routes.directed[0][3:] == (when, None)
    assert "leaving Fri 18 Dec 08:30" in result.text
    arrive = await _ask(
        ctx, origin="Bishan MRT", destination="Bedok Reservoir Park", arrive_by="2026-12-18 09:00"
    )
    assert routes.directed[1][3:] == (None, datetime(2026, 12, 18, 1, 0, tzinfo=UTC))
    assert "to arrive by Fri 18 Dec 09:00" in arrive.text
    assert (
        "leaving now"
        in (await _ask(ctx, origin="Bishan MRT", destination="Bedok Reservoir Park")).text
    )


async def test_times_that_cant_work_are_refused() -> None:
    ctx = _ctx(_maps(), FakeRoutes(options=[option("65")]))
    both = await _ask(ctx, origin="Bishan MRT", destination="Bedok Reservoir Park",
                      leave_at="2026-12-18 08:30", arrive_by="2026-12-18 09:00")  # fmt: skip
    assert "not both" in both.text and both.error is not None
    past = await _ask(
        ctx, origin="Bishan MRT", destination="Bedok Reservoir Park", leave_at="2026-12-17 08:30"
    )
    assert "already passed" in past.text and past.error is not None
    junk = await _ask(
        ctx, origin="Bishan MRT", destination="Bedok Reservoir Park", leave_at="tomorrow morning"
    )
    assert junk.error is not None


async def test_walking_and_driving_are_asked_without_times() -> None:
    routes = FakeRoutes(options=[Option(1500, 6200)])
    result = await _ask(
        _ctx(_maps(), routes), origin="Bishan MRT", destination="Bedok Reservoir Park",
        mode="drive", leave_at="2026-12-18 08:30",
    )  # fmt: skip
    assert routes.directed == [("fakePlaceBishan001", "fakePlaceBedokRes1", Mode.DRIVE, None, None)]
    assert "Option 1: 25 min, 6.2 km" in result.text and "without live traffic" in result.text
    assert result.buttons is not None and "travelmode%3D" not in result.buttons[0][0][1]
    assert "travelmode=driving" in result.buttons[0][0][1]


async def test_no_route_says_so_without_guessing_a_line() -> None:
    result = await _ask(
        _ctx(_maps(), FakeRoutes()), origin="Bishan MRT", destination="Bedok Reservoir Park"
    )
    assert "no public transport route" in result.text and "Japan" in result.text
    assert "don't guess" in result.text and "Option" not in result.text
    assert result.buttons is not None  # the map is still there to check


async def test_an_end_google_cant_find_is_named_and_nothing_is_routed() -> None:
    routes = FakeRoutes(options=[option("65")])
    result = await _ask(
        _ctx(_maps(), routes), origin="Nowhere Place", destination="Bedok Reservoir Park"
    )
    assert (
        "found nothing for the start 'Nowhere Place'" in result.text
        and "destination" not in result.text
    )
    both = await _ask(_ctx(_maps(), routes), origin="Nowhere", destination="Elsewhere")
    assert "the start 'Nowhere'" in both.text and "the destination 'Elsewhere'" in both.text
    assert routes.directed == [] and result.buttons is None


async def test_a_place_outside_the_users_city_is_searched_as_said() -> None:
    tower = fake_place("fakePlaceTokyoTwr1", "Tokyo Tower", location=Point(35.6586, 139.7454))
    places = FakePlaces(answers={"Tokyo Tower": [tower], "Bishan MRT, Singapore": [BISHAN]})
    routes = FakeRoutes()
    await _ask(_ctx(places, routes), origin="Bishan MRT", destination="Tokyo Tower")
    assert places.searches == ["Bishan MRT, Singapore", "Tokyo Tower, Singapore", "Tokyo Tower"]
    assert routes.directed[0][1] == "fakePlaceTokyoTwr1"


def test_exactly_the_name_said_beats_a_longer_one_elsewhere() -> None:
    gaming = fake_place(
        "fakeGaming000001", "Shibuya Gaming Station", location=Point(1.4900, 103.8900)
    )
    station = fake_place("fakeShibuya00001", "Shibuya Station", location=Point(35.6580, 139.7016))
    assert unclear("Shibuya Station", [gaming, station]) == []
    assert best_match("Shibuya Station", [gaming, station]) is station
    assert best_match("570123", [gaming, station]) is gaming  # no name match: Google's first


async def test_an_unclear_end_gives_the_candidates_to_ask_about() -> None:
    branches = [
        fake_place(
            "fakeStarbucks0001", "Starbucks", address="1 Orchard Rd", location=Point(1.30, 103.80)
        ),
        fake_place(
            "fakeStarbucks0003",
            "Starbucks",
            address="9 Woodlands Ave",
            location=Point(1.43, 103.84),
        ),
    ]
    routes = FakeRoutes(options=[option("65")])
    result = await _ask(
        _ctx(_maps(**{"Starbucks, Singapore": branches}), routes),
        origin="Starbucks", destination="Bedok Reservoir Park",
    )  # fmt: skip
    assert (
        "could be more than one place" in result.text
        and "- Starbucks (1 Orchard Rd)" in result.text
    )
    assert "- Starbucks (9 Woodlands Ave)" in result.text and "Ask the user which" in result.text
    assert routes.directed == []


async def test_home_and_work_are_asked_for_not_searched() -> None:
    places = _maps()
    result = await _ask(_ctx(places, FakeRoutes()), origin="Bishan MRT", destination="home")
    assert "don't know where" in result.text and "'home'" in result.text
    assert "home" not in " ".join(places.searches).casefold()


async def test_the_same_place_twice_needs_no_directions() -> None:
    places = _maps(**{"Bedok Reservoir Park, Singapore": [BISHAN]})
    result = await _ask(
        _ctx(places, FakeRoutes()), origin="Bishan MRT", destination="Bedok Reservoir Park"
    )
    assert "same place" in result.text


async def test_google_not_answering_is_said_plainly() -> None:
    down = await _ask(
        _ctx(_maps(), FakeRoutes(failing=True)),
        origin="Bishan MRT",
        destination="Bedok Reservoir Park",
    )
    assert "isn't answering" in down.text
    broken = FakePlaces(failing=True)
    assert (
        "isn't answering"
        in (await _ask(_ctx(broken, FakeRoutes()), origin="a", destination="b")).text
    )


async def test_without_maps_it_is_not_set_up() -> None:
    for places, routes in ((None, FakeRoutes()), (FakePlaces(), None), (None, None)):
        result = await _ask(_ctx(places, routes), origin="Bishan MRT", destination="Bedok")
        assert "aren't set up" in result.text and result.buttons is None


def test_the_maps_link_is_made_from_two_place_ids_and_names() -> None:
    url = maps_directions_url("idA000000001", "Café & Bar", "idB000000002", "Park", Mode.WALK)
    parts = urlsplit(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "www.google.com", "/maps/dir/")
    assert parse_qs(parts.query) == {
        "api": ["1"], "origin": ["Café & Bar"], "origin_place_id": ["idA000000001"],
        "destination": ["Park"], "destination_place_id": ["idB000000002"],
        "travelmode": ["walking"],
    }  # fmt: skip


async def test_the_canned_maps_of_the_evals_answer_like_google() -> None:
    places, routes = canned_maps(lambda: NOW, NOW)
    ctx = _ctx(None, None)
    ctx = replace(ctx, places=places, routes=routes)
    bus = await _ask(ctx, origin="Bishan MRT", destination="Bedok Reservoir Park")
    assert "bus 65" in bus.text and bus.buttons is not None
    tokyo = await _ask(ctx, origin="Shibuya Station", destination="Tokyo Tower")
    assert "no public transport route" in tokyo.text and "bus 65" not in tokyo.text
    assert "don't know where" in (await _ask(ctx, origin="Orchard", destination="home")).text
