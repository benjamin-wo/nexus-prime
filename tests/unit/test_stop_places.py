"""Where trip stops are: Wikipedia's coordinates (Wikidata, CC0), read from canned answers
and never from the real API, and the rules for keeping them on a trip's stops."""

from datetime import date
from typing import Any

import httpx
import pytest

from nexus.application.destination_photos import PhotoSourceError
from nexus.domain.stops import needs_place, wait_days
from nexus.domain.trips import Stop, keep_places
from nexus.infra.photos.wikipedia import USER_AGENT, WikipediaPhotos

KYOTO = {"type": "standard", "title": "Kyoto", "coordinates": {"lat": 35.0116, "lon": 135.768}}


def wiki(handler: Any) -> tuple[WikipediaPhotos, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        result: httpx.Response = handler(request)
        return result

    return WikipediaPhotos(httpx.AsyncClient(transport=httpx.MockTransport(record))), seen


def search_hit(title: str, index: int, lat: float | None = 1.0, lon: float = 2.0) -> dict[str, Any]:
    page: dict[str, Any] = {"title": title, "index": index}
    if lat is not None:
        page["coordinates"] = [{"lat": lat, "lon": lon, "primary": True}]
    return page


def answering(summary: dict[str, Any] | None, pages: list[dict[str, Any]]) -> Any:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/api/rest_v1/page/summary/"):
            return httpx.Response(404) if summary is None else httpx.Response(200, json=summary)
        assert request.url.path == "/w/api.php"
        return httpx.Response(200, json={"query": {"pages": pages}})

    return handler


async def test_the_summary_keeps_the_longitude_as_well() -> None:
    source, seen = wiki(answering(KYOTO, []))
    place = await source.place("Kyoto")
    assert place is not None
    assert (place.latitude, place.longitude) == (35.0116, 135.768)
    assert await source.locate("Kyoto", "Japan") == (35.0116, 135.768)
    assert all(r.headers["User-Agent"] == USER_AGENT for r in seen)
    assert [r.url.path for r in seen] == ["/api/rest_v1/page/summary/Kyoto"] * 2  # no search


async def test_a_summary_without_a_longitude_still_gives_the_latitude() -> None:
    odd = {"type": "standard", "title": "Kyoto", "coordinates": {"lat": 35.0}}
    source, _ = wiki(answering(odd, []))
    place = await source.place("Kyoto")
    assert place is not None and (place.latitude, place.longitude) == (35.0, None)


@pytest.mark.parametrize(
    "coords",
    [
        {"lat": 95, "lon": 10},
        {"lat": 10, "lon": 181},
        {"lat": "1", "lon": 2},
        {"lat": True, "lon": 2},
    ],
)
async def test_nonsense_coordinates_are_not_a_place(coords: dict[str, Any]) -> None:
    summary = {"type": "standard", "title": "Nowhere", "coordinates": coords}
    source, _ = wiki(answering(summary, []))
    assert await source.locate("Nowhere", None) is None


async def test_a_name_shared_by_places_is_found_by_searching_with_the_destination() -> None:
    disambiguation = {"type": "disambiguation", "title": "Springfield"}
    pages = [
        search_hit("Springfield, Illinois", 2, 39.8, -89.6),
        search_hit("Springfield Station", 1, None),  # no coordinates: skipped
        search_hit("Springfield, Japan", 3, 35.1, 136.9),
    ]
    source, seen = wiki(answering(disambiguation, pages))
    assert await source.locate("Springfield", "Japan") == (39.8, -89.6)  # the best ranked
    search = seen[-1]
    assert search.url.params["gsrsearch"] == "Springfield Japan"
    assert search.url.params["prop"] == "coordinates"


async def test_a_result_has_to_be_about_the_name() -> None:
    pages = [search_hit("Shinkansen", 1), search_hit("Gion, Kyoto", 2, 35.0, 135.8)]
    source, _ = wiki(answering(None, pages))
    assert await source.locate("Gion", "Japan") == (35.0, 135.8)
    unrelated, _ = wiki(answering(None, [search_hit("Shinkansen", 1)]))
    assert await unrelated.locate("Gion", "Japan") is None
    nothing, _ = wiki(answering(None, []))
    assert await nothing.locate("Gion", None) is None


async def test_a_name_that_isnt_a_title_is_not_asked_about() -> None:
    source, seen = wiki(answering(KYOTO, []))
    assert await source.locate("Bad [name]", None) is None
    assert seen == []


async def test_wikipedia_failing_is_an_error_not_no_place() -> None:
    source, _ = wiki(lambda request: httpx.Response(503))
    with pytest.raises(PhotoSourceError):
        await source.locate("Kyoto", "Japan")


def stop(name: str, **kw: Any) -> Stop:
    return Stop(name, date(2026, 11, 10), date(2026, 11, 12), **kw)


def test_stops_keep_their_places_when_saved_again() -> None:
    known = [stop("Kyoto", lat=35.0, lon=135.7), stop("Osaka", looked=date(2026, 11, 1))]
    again = keep_places([stop("kyoto "), stop("Osaka"), stop("Nara")], known)
    assert [(s.lat, s.lon, s.looked) for s in again] == [
        (35.0, 135.7, None),
        (None, None, date(2026, 11, 1)),
        (None, None, None),
    ]
    given = stop("Kyoto", lat=1.0, lon=2.0)
    assert keep_places([given], known) == (given,)  # its own are never replaced


def test_only_unplaced_stops_not_asked_lately_need_a_lookup() -> None:
    today = date(2026, 11, 10)
    assert needs_place(stop("Kyoto"), today)
    assert not needs_place(stop("Kyoto", lat=35.0, lon=135.7), today)
    assert not needs_place(stop("Kyoto", looked=date(2026, 11, 9)), today)
    assert needs_place(stop("Kyoto", looked=date(2026, 11, 7)), today)


def test_a_stop_that_fails_waits_a_day_then_two_four_and_seven() -> None:
    assert [wait_days(n) for n in (0, 1, 2, 3, 4, 9)] == [3, 1, 2, 4, 7, 7]
    today = date(2026, 11, 10)
    twice = stop("Kyoto", looked=date(2026, 11, 9), failed=2)
    assert not needs_place(twice, today)  # two days to wait
    assert needs_place(twice, date(2026, 11, 11))
    assert needs_place(stop("Kyoto", looked=date(2026, 11, 3), failed=30), today)  # a week at most
