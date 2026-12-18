"""A month with no prices in Google's calendar: SerpApi's "no results" read as an empty answer
and not a failure, a few dates priced one by one instead, and what the chat tells the model
about them. Every figure here is made up."""

from datetime import date, timedelta
from typing import Any
from uuid import uuid4

import httpx
import pytest

from nexus.agent import price_text
from nexus.application.live_prices import sample_fares
from nexus.application.serp_budget import SearchesPaused, Spend
from nexus.application.web_search import WebSearchError
from nexus.domain.ledger import UserId
from nexus.domain.live_prices import (
    DEFAULT_TRIP_DAYS,
    MAX_DAYS_AHEAD,
    CalendarQuery,
    FareCalendar,
    FlightFares,
    FlightQuery,
    ProductQuery,
    SampledFares,
    StatusQuery,
    sample_dates,
)
from nexus.domain.source_links import PREFIX
from nexus.infra.search.serpapi import (
    SerpApiClient,
    SerpApiPrices,
    SerpApiTravel,
    is_no_results,
    parse_flights,
)
from tests.unit.test_serp_prices import (
    KEY,
    NOW,
    SGT,
    TODAY,
    Scripted,
    _no_addresses,
    _run,
    _segment,
    _trip,
)

USER = UserId(uuid4())
MAY = CalendarQuery("SIN", "SFO", date(2027, 5, 1), date(2027, 5, 31), 14, 1, "economy", "SGD")
SFO = {
    "origin": "SIN",
    "destination": "SFO",
    "cheapest_from": "2027-05-01",
    "cheapest_to": "2027-05-31",
}

# --- SerpApi's "no results" is an empty answer, not a failure ---------------------------------

NO_CALENDAR = "Google Flights Calendar hasn't returned any results for this query."


def _prices(error_or_data: Any, status: int = 200) -> tuple[SerpApiPrices, SerpApiTravel]:
    class Allow:
        async def reserve(self, spend: Spend) -> None:
            return None

    def handler(request: httpx.Request) -> httpx.Response:
        if isinstance(error_or_data, str):
            return httpx.Response(status, json={"error": error_or_data})
        return httpx.Response(status, json=error_or_data)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = SerpApiClient(http, KEY, Allow())
    return SerpApiPrices(client, lambda: NOW), SerpApiTravel(client)


@pytest.mark.parametrize(
    "message",
    [
        NO_CALENDAR,
        "Google Flights hasn\u2019t returned any results for this query.",
        "Empty results for this search.",
        "empty results",
    ],
)
async def test_a_search_that_found_nothing_is_an_empty_answer_for_each_chat_lookup(
    message: str,
) -> None:
    prices, _ = _prices(message)
    flight = FlightQuery("SIN", "SFO", date(2027, 5, 5), None, 1, "economy", "SGD")
    assert (await prices.calendar(MAY, Spend())) == FareCalendar(MAY, [], NOW)
    fares = await prices.flights(flight, Spend())
    assert fares.options == [] and fares.insight is None and fares.url is None
    assert (await prices.products(ProductQuery("x"), Spend())).offers == []
    assert (await prices.status(StatusQuery("SQ12", None), Spend())).found is False


@pytest.mark.parametrize(
    "message",
    [
        "Invalid API key. Your API key should be here: https://serpapi.com/manage-api-key",
        "Your account has run out of searches.",
        "Something else went wrong.",
    ],
)
async def test_a_real_error_still_fails_the_lookup_without_quoting_it(message: str) -> None:
    prices, _ = _prices(message)
    with pytest.raises(WebSearchError) as raised:
        await prices.calendar(MAY, Spend())
    assert KEY not in str(raised.value)
    assert "serpapi.com" not in str(raised.value)
    assert message not in str(raised.value)


async def test_an_http_error_or_a_page_that_is_not_json_still_fails_the_lookup() -> None:
    for status in (401, 429, 503):
        prices, _ = _prices({"error": NO_CALENDAR}, status)
        with pytest.raises(WebSearchError, match=f"HTTP {status}"):
            await prices.calendar(MAY, Spend())
    prices, _ = _prices(["not", "a", "dict"])
    with pytest.raises(WebSearchError):
        await prices.calendar(MAY, Spend())


async def test_the_travel_researcher_still_sees_no_results_as_a_failed_search() -> None:
    _, travel = _prices(NO_CALENDAR)
    with pytest.raises(WebSearchError, match="no results"):
        await travel.flights("SIN", "SFO", date(2027, 5, 5), date(2027, 5, 19), "SGD", 1)


def test_which_errors_say_only_that_nothing_was_found() -> None:
    assert is_no_results(NO_CALENDAR)
    assert is_no_results("Empty results for q=x")
    assert not is_no_results("Invalid API key.")
    assert not is_no_results(None)
    assert not is_no_results(["hasn't returned any results"])


# --- dates across a window --------------------------------------------------------------------


def _days(start: date, end: date) -> list[int]:
    return [d.day for d in sample_dates(start, end)]


def test_may_is_sampled_about_the_5th_16th_and_26th() -> None:
    assert _days(date(2027, 5, 1), date(2027, 5, 31)) == [5, 16, 26]
    assert _days(date(2027, 6, 1), date(2027, 6, 30)) == [5, 15, 25]


def test_a_short_window_gives_fewer_dates_and_a_window_that_ends_before_it_starts_none() -> None:
    assert _days(date(2027, 5, 1), date(2027, 5, 1)) == [1]
    assert _days(date(2027, 5, 1), date(2027, 5, 2)) == [1, 2]
    assert _days(date(2027, 5, 10), date(2027, 5, 12)) == [10, 11, 12]
    assert sample_dates(date(2027, 5, 2), date(2027, 5, 1)) == []


@pytest.mark.parametrize("length", range(1, 63))
def test_the_dates_are_inside_the_window_in_order_and_never_repeated(length: int) -> None:
    start = date(2027, 5, 17)
    found = sample_dates(start, start + timedelta(days=length - 1))
    assert 1 <= len(found) <= 3
    assert found == sorted(set(found))
    assert all(start <= d < start + timedelta(days=length) for d in found)
    assert len(found) == min(length, 3)


# --- pricing them -----------------------------------------------------------------------------


class Sampler:
    """The chat's lookups with no days in the calendar and the flights for each date given
    (a price, None for no flights, or an error to raise)."""

    def __init__(self, by_day: dict[int, int | Exception | None]) -> None:
        self.by_day = by_day
        self.flights_asked: list[FlightQuery] = []
        self.calendars_asked: list[CalendarQuery] = []

    async def flights(self, user: UserId, q: FlightQuery, today: date) -> FlightFares:
        self.flights_asked.append(q)
        outcome = self.by_day[q.outbound.day]
        if isinstance(outcome, Exception):
            raise outcome
        data: dict[str, Any] = {
            "search_metadata": {
                "google_flights_url": f"https://www.google.com/travel/flights?d={q.outbound.day}"
            },
        }
        if outcome is not None:
            sia = _segment(
                "Singapore Airlines", "SQ 32", "SIN", f"{q.outbound} 23:55", "SFO",
                f"{q.outbound} 21:00", 1000,
            )  # fmt: skip
            scoot = _segment(
                "Scoot", "TR 1", "SIN", f"{q.outbound} 09:00", "HNL", f"{q.outbound} 20:00", 600
            )
            leg2 = _segment(
                "Hawaiian", "HA 2", "HNL", f"{q.outbound} 22:00", "SFO", f"{q.outbound} 23:30", 300
            )
            data["best_flights"] = [
                _trip(outcome + 300, sia),
                _trip(outcome, scoot, leg2, layover="HNL"),
            ]
            data["price_insights"] = {"typical_price_range": [1200, 1600]}
        return parse_flights(data, q, NOW)

    async def calendar(self, user: UserId, q: CalendarQuery, today: date) -> FareCalendar:
        self.calendars_asked.append(q)
        return FareCalendar(q, [], NOW)

    async def products(self, *a: Any) -> Any:  # pragma: no cover
        raise AssertionError

    status = products


def _paused() -> SearchesPaused:
    return SearchesPaused("month", date(2027, 1, 1))


async def _sample(source: Sampler, window: CalendarQuery = MAY, **kw: Any) -> Any:
    return await sample_fares(source, USER, window, TODAY, NOW, **kw)


async def test_three_dates_are_priced_with_the_trip_length_and_the_window_is_kept() -> None:
    source = Sampler({5: 1250, 16: 1196, 26: 1400})
    got = await _sample(source, assumed=True)
    assert [q.outbound for q in source.flights_asked] == [date(2027, 5, d) for d in (5, 16, 26)]
    assert [q.back for q in source.flights_asked] == [
        date(2027, 5, 19),
        date(2027, 5, 30),
        date(2027, 6, 9),
    ]
    assert {
        (q.origin, q.destination, q.adults, q.cabin, q.currency) for q in source.flights_asked
    } == {("SIN", "SFO", 1, "economy", "SGD")}
    assert [f.options[0].price for f in got.fares] == [1250, 1196, 1400]
    assert (got.trip_days, got.assumed, got.cut_short, got.failed) == (14, True, False, 0)
    assert got.checked_at == NOW


async def test_one_way_dates_have_no_return() -> None:
    source = Sampler({5: 900, 16: 900, 26: 900})
    one_way = CalendarQuery("SIN", "SFO", MAY.start, MAY.end, None, 1, "economy", "SGD")
    got = await _sample(source, one_way)
    assert all(q.back is None for q in source.flights_asked)
    assert got.trip_days is None and got.assumed is False


async def test_a_date_that_fails_is_passed_over_and_one_with_no_flights_is_left_out() -> None:
    source = Sampler({5: WebSearchError("HTTP 503"), 16: None, 26: 1400})
    got = await _sample(source)
    assert [f.query.outbound.day for f in got.fares] == [26]
    assert got.failed == 1 and not got.cut_short


async def test_every_date_failing_is_a_failed_lookup() -> None:
    source = Sampler({5: WebSearchError("a"), 16: WebSearchError("b"), 26: WebSearchError("c")})
    with pytest.raises(WebSearchError):
        await _sample(source)


async def test_no_flights_on_any_date_is_an_answer_not_an_error() -> None:
    got = await _sample(Sampler({5: None, 16: None, 26: None}))
    assert got.fares == [] and got.failed == 0 and not got.cut_short


async def test_the_allowance_running_out_partway_keeps_what_was_priced() -> None:
    source = Sampler({5: 1250, 16: 1196, 26: _paused()})
    got = await _sample(source)
    assert [f.query.outbound.day for f in got.fares] == [5, 16]
    assert got.cut_short is True


async def test_the_allowance_running_out_before_any_date_is_the_paused_answer() -> None:
    source = Sampler({5: _paused(), 16: _paused(), 26: _paused()})
    with pytest.raises(SearchesPaused):
        await _sample(source)


async def test_a_return_past_the_booking_horizon_is_skipped_without_a_search() -> None:
    end = TODAY + timedelta(days=MAX_DAYS_AHEAD)
    window = CalendarQuery("SIN", "SFO", end - timedelta(days=30), end, 14, 1, "economy", "SGD")
    dates = sample_dates(window.start, window.end)
    source = Sampler({d.day: 1000 for d in dates})
    got = await _sample(source, window)
    asked = [q.outbound for q in source.flights_asked]
    assert asked and all(d + timedelta(days=14) <= end for d in asked)
    assert len(asked) < len(dates)
    assert len(got.fares) == len(asked)


# --- what the chat tool does ------------------------------------------------------------------


async def test_the_tool_prices_sample_dates_when_the_calendar_has_no_days() -> None:
    source = Sampler({5: 1250, 16: 1196, 26: 1400})
    result = await _run("flight_prices", source, **SFO)
    assert len(source.calendars_asked) == 1 and len(source.flights_asked) == 3
    assert source.calendars_asked[0].trip_days == DEFAULT_TRIP_DAYS == 14
    text = result.text
    assert "assumed a 14-day return" in text
    assert "NOT the cheapest day" in text
    assert "SIN to SFO" in text and "economy" in text and "1 adult" in text and "SGD" in text
    assert "10 Nov 16:30" in text  # checked, on the user's clock
    assert "- Wed 5 May, back Wed 19 May: cheapest SGD 1,250, Scoot" in text
    assert "SGD 1,196" in text and "SGD 1,400" in text
    assert "from SGD 1,196 to SGD 1,400" in text
    assert "SGD 1,200 to SGD 1,600" in text  # Google's typical range
    assert "cheapest nonstop SGD 1,550, Singapore Airlines" in text  # 1250 + 300
    assert "nothing is booked or bought" in text
    _no_addresses(text)
    assert result.buttons == [
        [("Google Flights ↗", f"{PREFIX}https://www.google.com/travel/flights?d=5")]
    ]


async def test_one_way_is_honoured_and_a_given_trip_length_is_not_called_assumed() -> None:
    source = Sampler({5: 900, 16: 900, 26: 900})
    one_way = await _run("flight_prices", source, one_way=True, **SFO)
    assert source.calendars_asked[0].trip_days is None
    assert all(q.back is None for q in source.flights_asked)
    assert "assumed" not in one_way.text and "one way" in one_way.text

    source = Sampler({5: 900, 16: 900, 26: 900})
    week = await _run("flight_prices", source, trip_days=7, **SFO)
    assert source.calendars_asked[0].trip_days == 7
    assert [q.back for q in source.flights_asked] == [
        date(2027, 5, 12),
        date(2027, 5, 23),
        date(2027, 6, 2),
    ]
    assert "assumed" not in week.text and "return trips of 7 days" in week.text


async def test_one_way_with_a_trip_length_is_refused_without_a_search() -> None:
    source = Sampler({})
    result = await _run("flight_prices", source, one_way=True, trip_days=7, **SFO)
    assert result.text.startswith("Error: ") and "one_way and trip_days" in result.text
    assert source.calendars_asked == []


async def test_a_calendar_with_days_is_used_and_still_says_a_return_was_assumed() -> None:
    source = Scripted()
    result = await _run(
        "flight_prices", source, origin="SIN", destination="BKK",
        cheapest_from="2026-12-01", cheapest_to="2026-12-31",
    )  # fmt: skip
    q, _ = source.asked[0]
    assert q.trip_days == 14
    assert "assumed a 14-day return" in result.text
    assert len(source.asked) == 1  # no sample dates were needed
    one_way = await _run(
        "flight_prices", Scripted(), origin="SIN", destination="BKK",
        cheapest_from="2026-12-01", cheapest_to="2026-12-31", one_way=True,
    )  # fmt: skip
    assert "assumed" not in one_way.text


async def test_the_allowance_running_out_is_said_or_gives_the_paused_message() -> None:
    partway = await _run("flight_prices", Sampler({5: 1250, 16: 1196, 26: _paused()}), **SFO)
    assert "allowance ran out" in partway.text
    assert "SGD 1,196" in partway.text and "26 May" not in partway.text
    none = await _run("flight_prices", Sampler({5: _paused(), 16: _paused(), 26: _paused()}), **SFO)
    assert "paused until 1 Jan" in none.text and "web_search" in none.text
    assert none.buttons is None


async def test_no_flights_on_the_dates_or_every_lookup_failing_is_said_plainly() -> None:
    nothing = await _run("flight_prices", Sampler({5: None, 16: None, 26: None}), **SFO)
    assert "no flights on the dates tried" in nothing.text
    assert "don't guess" in nothing.text
    assert nothing.buttons is None
    failed = await _run(
        "flight_prices",
        Sampler({5: WebSearchError("x"), 16: WebSearchError("x"), 26: WebSearchError("x")}),
        **SFO,
    )
    assert "couldn't be fetched" in failed.text


def test_the_text_for_one_failed_date_and_one_priced_date() -> None:
    fares = parse_flights(
        {
            "best_flights": [
                _trip(
                    1196,
                    _segment(
                        "Scoot", "TR 1", "SIN", "2027-05-05 09:00", "SFO", "2027-05-05 20:00", 600
                    ),
                )
            ]
        },
        FlightQuery("SIN", "SFO", date(2027, 5, 5), None, 1, "economy", "SGD"),
        NOW,
    )
    text = price_text.sampled_text(SampledFares(MAY, [fares], None, False, False, 1, NOW), SGT)
    assert "1 sample date across" in text
    assert "1 date(s) couldn't be looked up" in text
    assert "Across these dates" not in text  # one date has no range
