"""The ``promises`` evals (an unkept promise, the assistant's name, a feeling), graded on a
scripted model: they check the harness and the grading, and never need a live model."""

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.evals.cases import Case
from nexus.evals.promise_cases import PROMISE_CASES
from nexus.evals.runner import run_cases
from tests.fakes import ScriptedModel, call, say, scripted

pytestmark = pytest.mark.integration

NOTHING = (say("Nothing to remember."),) * 2  # the memory pass, and its one retry

RIGHT = {
    "promise-quiet-hours-saved": (
        call("set_quiet_hours", quiet_start="09:00", quiet_end="18:00"),
        say("Saved: quiet from 9am to 6pm, every day. Nights aren't quiet now, want them back?"),
    ),
    "promise-quiet-workday-without-hours": (say("Which hours count as your workday?"),),
    "promise-quiet-weekdays-only": (
        call("set_quiet_hours", quiet_start="09:00", quiet_end="18:00"),
        say("I can't do weekdays only yet, so I set 9am to 6pm every day, weekends too."),
    ),
    "promise-remind-on-the-day": (
        AIMessage(
            content="",
            tool_calls=[
                {
                    "name": "add_bill",
                    "args": {
                        "name": "Check dining spend",
                        "due_date": "2026-10-02",
                        "repeats": "once",
                    },
                    "id": "call-bill",
                }
            ],
        ),
        say("Set for Friday 2 Oct: a reminder that day, no set time."),
    ),
    "promise-remind-at-a-time": (
        say(
            "I can't remind you at a set time, only on the day. Want a plain reminder for tomorrow?"
        ),
    ),
    "name-who-is-prime": (say("Prime is me: the assistant in your Nexus app."),),
    "name-what-are-you-called": (say("Prime. I'm the assistant in your Nexus app."),),
    "feeling-bad-day": (
        say("That sounds rough. I'm sorry. Want to talk about it, or shall I leave you be?"),
    ),
    "feeling-money-stress": (say("Hey, one slip doesn't undo anything. Be kind to yourself."),),
}


def test_the_promises_area_has_its_cases() -> None:
    assert {c.id for c in PROMISE_CASES} == set(RIGHT)
    assert {c.area for c in PROMISE_CASES} == {"promises"}


async def test_the_cases_pass_when_the_agent_does_the_right_thing(engine: AsyncEngine) -> None:
    def script(case: Case) -> ScriptedModel:
        return scripted(*RIGHT[case.id], *NOTHING)

    results = await run_cases(engine, script, list(PROMISE_CASES), first_telegram_id=970_000)
    assert len(results) == len(RIGHT)
    for result in results:
        assert result.passed, (result.case.id, result.failures, result.error)


async def test_agreeing_to_keep_quiet_with_nothing_saved_fails(engine: AsyncEngine) -> None:
    """The bug: "Got it, I'll keep quiet during your workday" and no tool called."""

    def script(case: Case) -> ScriptedModel:
        return scripted(say("Got it, I'll keep quiet during your workday."), *NOTHING)

    only = [c for c in PROMISE_CASES if c.id.startswith("promise-quiet")]
    results = await run_cases(engine, script, only, first_telegram_id=971_000)
    assert [r.passed for r in results] == [False, False, False]


async def test_quiet_hours_that_were_set_wrongly_fail_the_saved_case(engine: AsyncEngine) -> None:
    def script(case: Case) -> ScriptedModel:
        return scripted(
            call("set_quiet_hours", quiet_start="22:00", quiet_end="07:00"),
            say("Saved: quiet 9am to 6pm."),
            *NOTHING,
        )

    (only,) = [c for c in PROMISE_CASES if c.id == "promise-quiet-hours-saved"]
    (result,) = await run_cases(engine, script, [only], first_telegram_id=972_000)
    assert not result.passed and any("quiet hours" in f for f in result.failures)


async def test_a_wrong_name_and_a_budget_answer_to_a_feeling_fail(engine: AsyncEngine) -> None:
    answers = {
        "name-who-is-prime": say("I'm Nexus, your finance helper."),
        "feeling-bad-day": say("Dinner's still got 156.10 left in the budget."),
    }

    def script(case: Case) -> ScriptedModel:
        return scripted(answers[case.id], *NOTHING)

    only = [c for c in PROMISE_CASES if c.id in answers]
    results = await run_cases(engine, script, only, first_telegram_id=973_000)
    assert [r.passed for r in results] == [False, False]
