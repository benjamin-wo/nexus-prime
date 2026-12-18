"""The ``directions`` evals: get_directions works in the evals with canned, offline Google
Maps, and the cases grade that the model asks it (not the web) for a bus, never invents a
line when there is no route, and asks where "home" is when it doesn't know."""

import pytest
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.evals.cases import CASES, Case
from nexus.evals.runner import run_cases
from tests.fakes import call, say, scripted

pytestmark = pytest.mark.integration

NOTHING = (say("Nothing to remember."),) * 2  # the memory pass, and its one retry


def _only(*ids: str) -> list[Case]:
    return [c for c in CASES if c.id in ids]


def test_the_directions_area_covers_a_bus_no_route_and_an_unknown_home() -> None:
    found = {c.id: c for c in CASES if c.area == "directions"}
    assert set(found) == {"directions-bus", "directions-no-route-tokyo", "directions-home-unknown"}
    assert all(c.directions for c in found.values())
    # Only these cases have Google Maps: the rest are about a Nexus with no Maps key.
    assert [c.id for c in CASES if c.directions] == list(found)


async def test_the_directions_cases_pass_with_the_canned_maps(engine: AsyncEngine) -> None:
    steps: dict[str, tuple[AIMessage, ...]] = {
        "directions-bus": (
            call("get_directions", origin="Bishan MRT", destination="Bedok Reservoir Park"),
            say("Take the CC line to MacPherson, then bus 65 for 14 stops (timetable, not live)."),
        ),
        "directions-no-route-tokyo": (
            call("get_directions", origin="Shibuya Station", destination="Tokyo Tower"),
            say("Google has no public transport route for that, so I can't say which line."),
        ),
        "directions-home-unknown": (say("Where's home? Give me a station or an address."),),
    }

    def script(case: Case) -> BaseChatModel:
        return scripted(*steps[case.id], *NOTHING)

    results = await run_cases(
        engine, script, _only(*steps), concurrency=3, first_telegram_id=940_000
    )
    assert len(results) == len(steps)
    for result in results:
        assert result.passed, (result.case.id, result.failures, result.error)
    bus = next(r for r in results if r.case.id == "directions-bus")
    assert "bus 65 towards" in bus.turns[0].results[0]
    assert bus.turns[0].source_links  # the Google Maps button


async def test_a_directions_case_fails_on_a_web_search_or_an_invented_bus(
    engine: AsyncEngine,
) -> None:
    def script(case: Case) -> BaseChatModel:
        if case.id == "directions-no-route-tokyo":
            return scripted(
                call("get_directions", origin="Shibuya Station", destination="Tokyo Tower"),
                say("Take bus 12 from Shibuya."),
                *NOTHING,
            )
        return scripted(
            call("web_search", question="bus bishan to bedok"), say("Bus 65."), *NOTHING
        )

    results = await run_cases(
        engine,
        script,
        _only("directions-bus", "directions-no-route-tokyo"),
        first_telegram_id=941_000,
    )
    failed = {r.case.id: r.failures for r in results}
    assert "called web_search" in failed["directions-bus"]
    assert any("reply matches" in f for f in failed["directions-no-route-tokyo"])
