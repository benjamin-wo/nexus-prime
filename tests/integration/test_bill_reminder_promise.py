"""What Prime says about a bill's reminders is what is sent. "Remind me to call the vet
tomorrow at 10am" was answered "it'll reach you before 10" (5 of 6 pretend-user runs) and saved
a bill; reminders go out 7, 3 and 1 days before a due date, once each, at no time of the day, and
none on the day itself. Every name here is made up."""

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from nexus.agent.skills import SkillLibrary
from nexus.agent.tools import ToolContext, build_tools, run_tool
from nexus.application import bills as bill_cases
from nexus.application.users import RegisterUser, register_user
from nexus.domain.ledger import User
from tests.integration.conftest import UowFactory

pytestmark = pytest.mark.integration

TODAY = date(2026, 9, 28)


def at(day: date) -> datetime:
    """09:00 Singapore time on ``day``."""
    return datetime(day.year, day.month, day.day, 1, tzinfo=UTC)


async def sgt_user(uow: UowFactory) -> User:
    registration = await register_user(
        uow(),
        RegisterUser(
            telegram_user_id=4243,
            telegram_chat_id=4243,
            home_currency="SGD",
            timezone="Asia/Singapore",
        ),
    )
    return registration.user


async def add(uow: UowFactory, user: User, due: date, **fields: Any) -> str:
    args = {"name": "Call the vet", "due_date": due.isoformat(), "repeats": "once"} | fields
    spec = build_tools(lambda _: "")["add_bill"]
    result = await run_tool(spec, ToolContext(user, uow, at(TODAY)), args)
    assert result.error is None, result.text
    return result.text


@pytest.mark.parametrize("left", [0, 1, 2, 3, 5, 7, 8, 20])
async def test_the_days_the_tool_names_are_the_days_a_reminder_is_sent(
    uow: UowFactory, left: int
) -> None:
    user = await sgt_user(uow)
    due = TODAY + timedelta(days=left)
    text = await add(uow, user, due, counts_as_spending=False)
    sent: list[date] = []
    for n in range(left + 3):  # a sweep at 09:00 each day, until after the due day
        day = TODAY + timedelta(days=n)
        if await bill_cases.send_reminders(uow, user, now=at(day)):
            sent.append(day)
    assert ("soon" in text) == (TODAY in sent)
    for day in sent:
        if day != TODAY:
            assert f"{day:%a %-d %b}" in text, (day, text)
    promised = text.partition(". ")[2]  # after "Added ...: due ... (Mon 28 Sep)."
    named = [
        d for d in (due - timedelta(days=k) for k in (7, 3, 1, 0)) if f"{d:%a %-d %b}" in promised
    ]
    assert named == [d for d in sent if d != TODAY], text
    assert due in sent  # the day itself is always one of them


@pytest.mark.parametrize("left", [0, 1, 4, 30])
async def test_it_says_plainly_that_no_reminder_comes_at_a_time_of_day(
    uow: UowFactory, left: int
) -> None:
    user = await sgt_user(uow)
    text = await add(uow, user, TODAY + timedelta(days=left))
    assert "7, 3 and 1 days before" not in text or left > 7  # never a blanket promise
    assert "not at a time of day" in text and "set time" in text


async def test_a_bill_due_tomorrow_says_one_reminder_soon_and_one_on_the_day(
    uow: UowFactory,
) -> None:
    user = await sgt_user(uow)
    text = await add(uow, user, TODAY + timedelta(days=1), counts_as_spending=False)
    assert "soon" in text and "Tue 29 Sep" in text and "no other" not in text
    assert "before 10" not in text and "tomorrow at" not in text


async def test_a_bill_due_today_says_one_reminder_soon_and_no_other(uow: UowFactory) -> None:
    user = await sgt_user(uow)
    text = await add(uow, user, TODAY, counts_as_spending=False)
    assert "One reminder goes out soon" in text and "no other" in text


async def test_the_skill_and_the_tool_say_what_to_tell_a_user_who_asks_for_a_time() -> None:
    skills = SkillLibrary.load(on=("bills",))
    body = skills.body("bills").lower()
    assert "never at a time of day" in body and "can't remind" in body
    description = build_tools(lambda _: "")["add_bill"].description.lower()
    assert "time of day" in description and "can't" in description
