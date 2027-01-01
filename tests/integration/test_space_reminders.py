"""A space's tasks send nothing: Prime must never say or imply they remind anyone, and must say
what does (a bill's reminder). "Remind me the day before each one" once got "Both reminders are
in" for two page tasks. Made-up data."""

import pytest

from nexus.agent.skills import SkillLibrary
from nexus.agent.tools.space_items import TASKS_SEND_NOTHING
from nexus.domain.ledger import UserId
from tests.integration.conftest import UowFactory
from tests.integration.test_space_tools import items_of, on, run, seed

pytestmark = pytest.mark.integration


async def test_adding_a_task_tells_the_model_that_it_sends_nothing(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    text, error, _ = await run(
        uow,
        alice,
        "update_space_items",
        {
            "space": "Spring 5k",
            "changes": [
                {"action": "add", "kind": "task", "title": "Eye clinic", "due": "2026-10-06"}
            ],
        },
    )
    assert error is None and TASKS_SEND_NOTHING in text
    assert "sends no reminder or message" in text and "add_bill" in text
    assert "7, 3 and 1 days" in text and "never at a time" in text
    assert any(i.data.kind == "task" for i in await items_of(uow, alice, mine.id))


async def test_a_change_that_is_not_about_a_task_says_nothing_of_reminders(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    text, error, _ = await run(
        uow,
        alice,
        "update_space_items",
        {
            "space": "Spring 5k",
            "changes": [{"action": "add", "kind": "person", "name": "Mei", "status": "in"}],
        },
    )
    assert error is None and "reminder" not in text.lower()


def test_the_skill_says_what_a_page_never_does_and_what_does_remind() -> None:
    body = SkillLibrary.load(on=("spaces",)).body("spaces")
    flat = " ".join(body.split())
    assert "Nothing on a space's page ever sends a message" in flat
    assert "never add a task to stand in for a reminder" in flat
    assert "load the bills skill" in flat and "7, 3 and 1 days" in flat
    assert "Never offer to remind or message them unasked" in flat
    assert "An amount that repeats" in flat  # and the weekly budget rule beside it
