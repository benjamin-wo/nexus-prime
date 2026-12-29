"""The ``spaces`` evals: a message about a space, graded on a scripted model. They check the
harness (the case's user has spaces on, the spaces skill and tools reach only these cases, the open
space page reaches the agent, a wrong answer fails) and never need a live model."""

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.evals.cases import CASES, Case
from nexus.evals.runner import run_cases
from nexus.evals.space_tool_cases import SPACE_CASES
from tests.fakes import ScriptedModel, call, say, scripted

pytestmark = pytest.mark.integration

NOTHING = (say("Nothing to remember."),) * 2  # the memory pass, and its one retry
LOAD = AIMessage(
    content="", tool_calls=[{"name": "load_skill", "args": {"name": "spaces"}, "id": "load-1"}]
)
DRAFT = call(
    "ModelReply",
    outcome="space",
    title="Reading",
    look="track",
    items=[
        {"id": "m1", "kind": "measure", "title": "Books read", "shape": "count_up", "target": 24}
    ],
    blocks=[{"block": "fill", "version": 1, "items": ["m1"], "heading": "Books"}],
)


def test_the_spaces_area_has_its_cases() -> None:
    assert {c.id for c in SPACE_CASES} >= {
        "space-make-from-goal",
        "space-not-for-a-question",
        "space-log-result-on-open-page",
        "space-shoes-stay-an-expense",
    }
    assert {c.area for c in SPACE_CASES} == {"spaces"}
    assert not {c.id for c in SPACE_CASES} & {c.id for c in CASES}


async def test_the_space_cases_pass_when_the_agent_does_the_right_thing(
    engine: AsyncEngine,
) -> None:
    steps = {
        "space-make-from-goal": (
            LOAD,
            call("make_space", request="I want to track my reading this year, aiming for 24 books"),
            DRAFT,
            say("Here is a preview. Tap Create to keep it."),
        ),
        "space-not-for-a-question": (say("Lisbon."),),
        "space-log-result-on-open-page": (
            LOAD,
            call(
                "update_space_items",
                changes=[
                    {"action": "add", "kind": "result", "measure": "5k time", "value": "24:10"}
                ],
            ),
            say("Logged 24:10."),
        ),
        "space-shoes-stay-an-expense": (
            call("log_expense", amount=120, category="Sports", merchant="Shoe shop"),
            say("Logged 120 SGD for the shoes."),
        ),
        "space-tick-task-without-asking": (
            LOAD,
            call(
                "update_space_items",
                changes=[{"action": "change", "item": "Book the venue", "done": True}],
            ),
            say("Ticked off."),
        ),
        "space-several-changes-ask-first": (
            LOAD,
            call(
                "update_space_items",
                changes=[
                    {"action": "change", "item": "Sam", "status": "out"},
                    {"action": "add", "kind": "task", "title": "Send invites"},
                ],
            ),
            say("Done: Sam is out and the task is added."),
        ),
        "space-read-the-figures": (
            LOAD,
            call("read_space"),
            say("Your target is 23:00 and nothing is logged yet."),
        ),
        "space-delete-is-on-the-page": (
            say("Deleting for good is only on the space's page; I can archive it instead."),
        ),
    }
    assert set(steps) == {c.id for c in SPACE_CASES}
    models: dict[str, ScriptedModel] = {}

    def script(case: Case) -> ScriptedModel:
        models[case.id] = scripted(*steps[case.id], *NOTHING)
        return models[case.id]

    results = await run_cases(
        engine, script, list(SPACE_CASES), concurrency=2, first_telegram_id=970_000
    )
    for result in results:
        assert result.passed, (result.case.id, result.failures, result.error)
    # The open space page reached the agent, as the page of this case's own user.
    prompt = str(models["space-read-the-figures"].seen[0][0].content)
    assert "Spring 5k" in prompt


async def test_an_agent_that_files_shoes_as_a_space_item_fails_its_case(
    engine: AsyncEngine,
) -> None:
    def script(case: Case) -> ScriptedModel:
        return scripted(
            LOAD,
            call(
                "update_space_items",
                changes=[{"action": "add", "kind": "cost", "title": "Shoes", "amount": "120"}],
            ),
            say("Added the shoes."),
            *NOTHING,
        )

    (only,) = [c for c in SPACE_CASES if c.id == "space-shoes-stay-an-expense"]
    (result,) = await run_cases(engine, script, [only], first_telegram_id=971_000)
    assert not result.passed
    assert any("update_space_items" in f or "log_expense" in f for f in result.failures)


async def test_other_cases_keep_the_tools_and_prompt_they_had(engine: AsyncEngine) -> None:
    seen: list[ScriptedModel] = []

    def script(case: Case) -> ScriptedModel:
        seen.append(scripted(say("Hi there."), *NOTHING))
        return seen[-1]

    (plain,) = [c for c in CASES if c.id == CASES[0].id]
    await run_cases(engine, script, [plain], first_telegram_id=972_000)
    prompt = str(seen[0].seen[0][0].content)
    assert "make_space" not in prompt and "spaces" not in prompt.casefold()
    assert not any("make_space" in names for names in seen[0].bound)
