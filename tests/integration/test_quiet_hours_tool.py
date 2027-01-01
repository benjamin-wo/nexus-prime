"""Quiet hours have a tool of their own, so "don't message me during my workday" is saved, not
just agreed to: the result says exactly what is now set. Made-up user, no market data."""

from datetime import time
from typing import Any

import pytest

from nexus.agent.skills import SkillLibrary
from nexus.agent.tools import ToolContext, build_tools, run_tool
from nexus.application import notifications as notify_cases
from nexus.domain.errors import InvalidInput
from nexus.domain.ledger import User
from tests.integration.conftest import UowFactory
from tests.integration.test_email import person
from tests.integration.test_moves import RATES
from tests.integration.test_quotes import MON_OPEN

pytestmark = pytest.mark.integration


async def run(uow: UowFactory, user: User, args: dict[str, Any]) -> tuple[str, bool]:
    tools = build_tools(lambda _: "")
    result = await run_tool(tools["set_quiet_hours"], ToolContext(user, uow, MON_OPEN, RATES), args)
    assert result.error is None, result.text
    return result.text, result.wrote


async def test_a_workday_window_is_saved_and_the_result_says_what_was_saved(
    uow: UowFactory,
) -> None:
    user = await person(uow)
    text, wrote = await run(uow, user, {"quiet_start": "09:00", "quiet_end": "18:00"})
    assert wrote
    assert text.startswith("Saved. Quiet hours are 9am to 6pm, every day of the week")
    assert "can't set different days" in text and "urgent" in text
    assert "Nights are NOT quiet" in text  # the one window took the place of 11pm to 8am
    saved = await notify_cases.get_settings(uow(), user.id)
    assert (saved.quiet_start, saved.quiet_end) == (time(9), time(18))


async def test_with_nothing_given_it_shows_the_window_and_changes_nothing(
    uow: UowFactory,
) -> None:
    user = await person(uow)
    text, wrote = await run(uow, user, {})
    assert not wrote and text.startswith("Quiet hours are 11pm to 8am, every day")
    assert "Nights are NOT quiet" not in text
    await run(uow, user, {"quiet_start": "22:00"})  # only the start: the end is kept
    saved = await notify_cases.get_settings(uow(), user.id)
    assert (saved.quiet_start, saved.quiet_end) == (time(22), time(8))


async def test_equal_times_turn_quiet_hours_off(uow: UowFactory) -> None:
    user = await person(uow)
    text, _ = await run(uow, user, {"quiet_start": "08:00", "quiet_end": "08:00"})
    assert text.startswith("Saved. Quiet hours are off")


async def test_an_unreadable_time_is_refused_with_nothing_saved(uow: UowFactory) -> None:
    user = await person(uow)
    tools = build_tools(lambda _: "")
    result = await run_tool(
        tools["set_quiet_hours"],
        ToolContext(user, uow, MON_OPEN, RATES),
        {"quiet_start": "workday"},
    )
    assert result.error is not None and "HH:MM" in result.text
    with pytest.raises(InvalidInput):
        notify_cases.parse_clock("25:00")
    assert (await notify_cases.get_settings(uow(), user.id)).quiet_start == time(23)


def test_the_updates_skill_offers_the_tool_and_says_what_cannot_be_done() -> None:
    skills = SkillLibrary.load(on=("updates",))
    body = skills.body("updates").lower()
    assert "set_quiet_hours" in body and "weekdays only" in body and "isn't possible" in body
    description = build_tools(lambda _: "")["set_quiet_hours"].description.lower()
    assert "workday" in description and "can't" in description
