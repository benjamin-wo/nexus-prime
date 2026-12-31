"""A turn that is cut short tells the user what was done in the words meant for them: a tool's
answer carries instructions for the model too ("do not ask whether...", "quote them as they
are"), and those are never shown. Every name and figure here is made up."""

from typing import Any

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from nexus.agent.graph import MAX_STEPS
from nexus.agent.tools import run_tool
from nexus.agent.turn import SAID, WROTE, done_this_turn
from nexus.domain.ledger import Direction, UserId
from nexus.domain.money import Money
from tests.fakes import NOW, call, scripted
from tests.integration.conftest import UowFactory
from tests.integration.test_agent import build, only
from tests.integration.test_itinerary_slots import LATER, make, plan
from tests.integration.test_space_tools import agent, on, open_page, seed

pytestmark = pytest.mark.integration

INSTRUCTIONS = (
    "The user said this on the page",
    "do not ask",
    "load the spaces skill",
    "transaction_id",
    "finished figures",
    "quote them",
    "Where it stands now",
    "(no block shows it)",
    "Asking the user with buttons",
    "Mention the question",
    "(say so)",
    "(Saved, but nothing",
    "Say plainly",
    "was refused",
)


def clean(text: str) -> None:
    left = [p for p in INSTRUCTIONS if p.lower() in text.lower()]
    assert not left, f"{left} reached the user: {text!r}"


def wrote(content: str, **kwargs: Any) -> ToolMessage:
    return ToolMessage(content=content, tool_call_id="t", additional_kwargs={WROTE: True, **kwargs})


def test_a_turn_cut_short_shows_what_a_tool_said_for_the_user_and_not_its_instructions() -> None:
    marked = wrote("Added a task.\nDo not tell the user the id.", **{SAID: "Added a task."})
    plain = wrote("Logged: 5.50 SGD · Starbucks")
    read = ToolMessage(content="a long readout", tool_call_id="r", additional_kwargs={WROTE: False})
    turn = [HumanMessage(content="hi"), AIMessage(content=""), marked, plain, read]
    assert done_this_turn(turn) == "Added a task. Logged: 5.50 SGD · Starbucks."


async def test_the_expense_said_on_a_space_page_cut_short_shows_only_the_expense(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    model = scripted(
        call("log_expense", amount="221", merchant="pork and beef"),
        *[call("list_spaces") for _ in range(MAX_STEPS - 1)],
    )
    service = agent(uow, model, scripted())
    page = open_page(mine)
    reply = only(await service.handle_text(alice, "bought pork, 221", "tg:1:1", page=page))
    assert reply.text.startswith("I stopped partway. Already done: Logged: 2026-09-28")
    assert "pork and beef" in reply.text
    clean(reply.text)


async def test_a_space_change_cut_short_shows_only_the_change(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    add = {"space": str(mine.id), "changes": [{"action": "add", "kind": "task", "title": "Bibs"}]}
    model = scripted(
        call("update_space_items", **add),
        *[call("list_spaces") for _ in range(MAX_STEPS - 1)],
    )
    service = agent(uow, model, scripted())
    reply = only(await service.handle_text(alice, "add a task: bibs", "tg:2:1"))
    assert reply.text.startswith('I stopped partway. Already done: In "Spring 5k"')
    assert "added a task" in reply.text
    clean(reply.text)
    # What the model was given is the whole answer, readout and all.
    seen = [str(m.content) for m in model.seen[1] if isinstance(m, ToolMessage)]
    assert any("Where it stands now" in text for text in seen)


async def test_a_category_change_that_offers_a_rule_cut_short_shows_only_the_change(
    uow: UowFactory, alice: UserId
) -> None:
    from nexus.application.transactions import NewTransaction, log_transaction

    ride = await log_transaction(
        uow(), alice, NewTransaction(Direction.OUT, Money.of("12", "SGD"), NOW, counterparty="Grab")
    )
    model = scripted(
        call("edit_transaction", transaction_id=str(ride.id), category="Transport"),
        *[call("list_categories") for _ in range(MAX_STEPS - 1)],
    )
    service = build(uow, model)
    confirm = only(await service.handle_text(alice, "grab was transport", "tg:3:1"))
    done = only(await service.resolve(alice, confirm.buttons[0][0].data.split(":")[1], True))
    assert done.text.startswith("I stopped partway. Already done: Updated: ")
    clean(done.text)


async def test_an_entry_without_a_time_cut_short_says_it_has_none_and_nothing_more(
    uow: UowFactory,
) -> None:
    d = await make(uow)
    await d.put(plan("Open all day", LATER, "09:00", ends_at="23:00"))
    result = await run_tool(
        d.tools["add_to_itinerary"],
        d.ctx,
        {"kind": "activity", "name": "Hill Fort", "day": LATER},
    )
    assert "Not given a time" in result.text and "(say so)" in result.text  # the model's
    assert result.said is not None and "Not given a time" in result.said
    clean(result.said)


async def test_a_list_with_one_refused_change_cut_short_says_so_without_the_instructions(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    changes = [
        {"action": "add", "kind": "task", "title": "Bibs"},
        {"action": "add", "kind": "cost"},
    ]
    model = scripted(
        call("update_space_items", space=str(mine.id), changes=changes),
        *[call("list_spaces") for _ in range(MAX_STEPS)],
    )
    service = agent(uow, model, scripted())
    replies = await service.handle_text(alice, "add bibs and a cost", "tg:3:1")
    confirm = next(
        (b.data for row in only(replies).buttons for b in row if b.label == "Confirm"), ""
    )
    reply = only(await service.press(alice, confirm)) if confirm else only(replies)
    assert "added a task" in reply.text and "1 other change was not saved." in reply.text
    clean(reply.text)
