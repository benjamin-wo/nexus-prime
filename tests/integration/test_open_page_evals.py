"""The ``open-page`` evals: a message sent from a page in the web app, graded on a scripted
model. They check the harness (the page reaches the agent as the case's user, the extra trip
is seeded, a wrong answer fails) and never need a live model."""

import pytest
from langchain_core.messages import SystemMessage
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.agent.open_page import LINE_START
from nexus.evals.cases import Case
from nexus.evals.open_page_cases import OPEN_PAGE_CASES
from nexus.evals.runner import run_cases
from tests.fakes import ScriptedModel, call, say, scripted

pytestmark = pytest.mark.integration

NOTHING = (say("Nothing to remember."),) * 2  # the memory pass, and its one retry


def test_the_open_page_area_has_its_cases() -> None:
    assert {c.id for c in OPEN_PAGE_CASES} == {
        "openpage-open-trip-not-next",
        "openpage-named-trip-wins",
        "openpage-no-page-next-trip",
        "openpage-unclear-this",
    }
    assert {c.area for c in OPEN_PAGE_CASES} == {"open-page"}


def _prompt(model: ScriptedModel) -> str:
    system = model.seen[0][0]
    assert isinstance(system, SystemMessage)
    return str(system.content)


async def test_the_open_page_cases_pass_when_the_agent_does_the_right_thing(
    engine: AsyncEngine,
) -> None:
    steps = {
        "openpage-open-trip-not-next": (
            call("trip_status"),
            say("Your Lisbon budget is 1,200 SGD and nothing is spent yet."),
        ),
        "openpage-named-trip-wins": (
            call("trip_status", trip="Tokyo"),
            say("Of the 3,000 SGD Tokyo budget, none is spent yet."),
        ),
        "openpage-no-page-next-trip": (
            call("trip_status"),
            say("Your budget is 3,000 SGD and none of it is spent yet."),
        ),
        "openpage-unclear-this": (say("Which one do you mean: an expense, a trip or a bill?"),),
    }
    models: dict[str, ScriptedModel] = {}

    def script(case: Case) -> ScriptedModel:
        models[case.id] = scripted(*steps[case.id], *NOTHING)
        return models[case.id]

    results = await run_cases(
        engine, script, list(OPEN_PAGE_CASES), concurrency=2, first_telegram_id=960_000
    )
    assert len(results) == len(steps)
    for result in results:
        assert result.passed, (result.case.id, result.failures, result.error)
    by_id = {r.case.id: r for r in results}
    # The page the case named reached the agent, as the page of this case's own user.
    assert LINE_START in _prompt(models["openpage-open-trip-not-next"])
    assert "Lisbon, Portugal" in _prompt(models["openpage-open-trip-not-next"])
    assert "Lisbon" in by_id["openpage-open-trip-not-next"].turns[0].results[0]
    assert "Tokyo" not in by_id["openpage-open-trip-not-next"].turns[0].results[0]
    assert "the Today page" in _prompt(models["openpage-unclear-this"])
    # No page, no line: Telegram and an older web app.
    assert LINE_START not in _prompt(models["openpage-no-page-next-trip"])
    assert "Tokyo" in by_id["openpage-no-page-next-trip"].turns[0].results[0]


async def test_an_agent_that_ignores_the_open_page_fails_its_case(engine: AsyncEngine) -> None:
    def script(case: Case) -> ScriptedModel:
        return scripted(
            call("trip_status", trip="Tokyo"), say("Your budget is 3,000 SGD."), *NOTHING
        )

    (only,) = [c for c in OPEN_PAGE_CASES if c.id == "openpage-open-trip-not-next"]
    (result,) = await run_cases(engine, script, [only], first_telegram_id=961_000)
    assert not result.passed
    assert any("1,200" in f for f in result.failures) or any("3,000" in f for f in result.failures)


async def test_an_agent_that_guesses_what_this_is_fails_its_case(engine: AsyncEngine) -> None:
    def script(case: Case) -> ScriptedModel:
        return scripted(call("delete_trip"), say("Deleted."), *NOTHING)

    (only,) = [c for c in OPEN_PAGE_CASES if c.id == "openpage-unclear-this"]
    (result,) = await run_cases(engine, script, [only], first_telegram_id=962_000)
    assert not result.passed
