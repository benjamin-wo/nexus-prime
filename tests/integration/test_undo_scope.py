"""The Undo under a reply takes back that reply's changes and nothing else: not what another
reply, a job or the web app did since, and not twice. Every name and figure here is made up."""

import asyncio
from decimal import Decimal

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application import transactions as tx_cases
from nexus.application import undo_scope
from nexus.application.ports import LedgerQuery
from nexus.domain.ledger import Direction, UserId
from nexus.domain.money import Money
from nexus.infra.db.tables import transaction_revisions
from tests.fakes import NOW, call, say, scripted, undo_data
from tests.integration.conftest import UowFactory
from tests.integration.test_agent import build, ledger, only
from tests.integration.test_web_api import World, owner_and_invite
from tests.integration.test_web_api import world as world

pytestmark = pytest.mark.integration


def log(amount: str, merchant: str) -> AIMessage:
    return call("log_expense", amount=amount, merchant=merchant, category="Dining Out")


async def logged(uow: UowFactory, alice: UserId, model: object, text: str, ref: str) -> str:
    """Send ``text``; the data of the Undo under the reply."""
    reply = only(await build(uow, model).handle_text(alice, text, ref))  # type: ignore[arg-type]
    return undo_data(reply)


async def test_a_reply_that_changed_no_undoable_thing_has_no_undo(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted(
        log("5.50", "Kopi"),
        say("Logged."),
        call("set_budget", amount="400", category="Groceries"),
        say("Groceries budget set to 400."),
    )
    agent = build(uow, model)
    coffee = only(await agent.handle_text(alice, "coffee 5.50", "tg:1:1"))
    budget = only(await agent.handle_text(alice, "set a groceries budget of 400", "tg:1:2"))
    assert budget.text == "Groceries budget set to 400."
    assert budget.buttons == []  # a budget has no Undo, so the button is not offered

    # The coffee's own Undo takes the coffee off, and the budget stays.
    taken = only(await agent.press(alice, undo_data(coffee)))
    assert taken.text.startswith("Undone: ") and "5.50" in taken.text and "Kopi" in taken.text
    assert await ledger(uow, alice) == []
    async with uow() as tx:
        assert [b.limit for b in await tx.planning.list_budgets(alice)] == [Money.of("400", "SGD")]


async def test_each_undo_takes_back_only_its_own_reply(uow: UowFactory, alice: UserId) -> None:
    model = scripted(log("4", "Kopi"), say("Logged."), log("12", "Lunch"), say("Logged."))
    agent = build(uow, model)
    first = undo_data(only(await agent.handle_text(alice, "kopi 4", "tg:1:1")))
    second = undo_data(only(await agent.handle_text(alice, "lunch 12", "tg:1:2")))
    assert first != second

    # The older reply's Undo, tapped first, takes the older entry: not the newest one.
    done = only(await agent.press(alice, first))
    assert "Kopi" in done.text and "Lunch" not in done.text
    assert await ledger(uow, alice) == [("out", Decimal("12"))]
    only(await agent.press(alice, second))
    assert await ledger(uow, alice) == []


async def test_a_second_tap_changes_nothing(uow: UowFactory, alice: UserId) -> None:
    model = scripted(log("4", "Kopi"), say("Logged."), log("12", "Lunch"), say("Logged."))
    agent = build(uow, model)
    first = undo_data(only(await agent.handle_text(alice, "kopi 4", "tg:1:1")))
    second = undo_data(only(await agent.handle_text(alice, "lunch 12", "tg:1:2")))
    only(await agent.press(alice, second))
    again = only(await agent.press(alice, second))
    assert again.text == "That is already undone."
    assert await ledger(uow, alice) == [("out", Decimal("4"))]  # the older one is untouched
    only(await agent.press(alice, first))
    assert await ledger(uow, alice) == []


async def test_two_taps_at_once_undo_it_once(uow: UowFactory, alice: UserId) -> None:
    model = scripted(log("4", "Kopi"), say("Logged."), log("12", "Lunch"), say("Logged."))
    agent = build(uow, model)
    await agent.handle_text(alice, "kopi 4", "tg:1:1")
    second = undo_data(only(await agent.handle_text(alice, "lunch 12", "tg:1:2")))
    one, two = await asyncio.gather(agent.press(alice, second), agent.press(alice, second))
    texts = sorted([only(one).text, only(two).text])
    assert texts[0] == "That is already undone." and texts[1].startswith("Undone: ")
    assert await ledger(uow, alice) == [("out", Decimal("4"))]


async def test_a_reply_with_two_changes_has_one_undo_for_both(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted(
        log("4", "Kopi"),
        log("12", "Lunch"),
        say("Logged both."),
        log("7", "Taxi"),
        say("Logged."),
    )
    agent = build(uow, model)
    both = undo_data(only(await agent.handle_text(alice, "kopi 4 and lunch 12", "tg:1:1")))
    await agent.handle_text(alice, "taxi 7", "tg:1:2")
    done = only(await agent.press(alice, both))
    assert "Kopi" in done.text and "Lunch" in done.text and "Taxi" not in done.text
    assert await ledger(uow, alice) == [("out", Decimal("7"))]


async def test_an_older_undo_will_not_take_back_a_newer_change_to_the_same_entry(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted(log("4", "Kopi"), say("Logged."))
    agent = build(uow, model)
    first = undo_data(only(await agent.handle_text(alice, "kopi 4", "tg:1:1")))
    [tx] = (await tx_cases.list_ledger(uow(), alice, LedgerQuery())).items

    # The entry is changed again, from the web, say (its own revision, not the first reply's).
    await tx_cases.edit_transaction(
        uow(), alice, tx.id, tx_cases.TransactionChanges(amount=Money.of("5", "SGD"))
    )
    said = only(await agent.press(alice, first)).text
    assert "can't be undone from here" in said and "Nothing was changed" in said
    assert await ledger(uow, alice) == [("out", Decimal("5"))]


async def test_an_old_undo_button_from_before_this_change_is_refused_safely(
    uow: UowFactory, alice: UserId
) -> None:
    agent = build(uow, scripted(log("4", "Kopi"), say("Logged.")))
    await agent.handle_text(alice, "kopi 4", "tg:1:1")
    said = only(await agent.press(alice, "act:undo")).text
    assert "older message" in said and "can't tell which change" in said
    assert await ledger(uow, alice) == [("out", Decimal("4"))]
    assert only(await agent.press(alice, "act:undo:nonsense")).text == "I don't know that button."
    assert await ledger(uow, alice) == [("out", Decimal("4"))]


async def test_a_job_logging_something_meanwhile_is_not_in_the_undo(
    uow: UowFactory, alice: UserId
) -> None:
    agent = build(uow, scripted(log("4", "Kopi"), say("Logged.")))
    first = undo_data(only(await agent.handle_text(alice, "kopi 4", "tg:1:1")))
    # Something else logs an entry for the same person (a job, the web app): its revision is
    # not the reply's, whichever comes first.
    await tx_cases.log_transaction(
        uow(),
        alice,
        tx_cases.NewTransaction(Direction.OUT, Money.of("9", "SGD"), NOW, counterparty="Bakery"),
    )
    only(await agent.press(alice, first))
    assert await ledger(uow, alice) == [("out", Decimal("9"))]


async def test_typing_undo_names_what_it_took_back_and_offers_no_undo(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted(
        log("5.50", "Kopi"),
        say("Logged."),
        call("undo_last_change"),
        say("Took the 5.50 Kopi off."),
    )
    agent = build(uow, model)
    await agent.handle_text(alice, "kopi 5.50", "tg:1:1")
    reply = only(await agent.handle_text(alice, "undo", "tg:1:2"))
    assert reply.buttons == []  # undoing is not itself something to undo
    told = [m for m in model.seen[-1] if getattr(m, "name", "") == "undo_last_change"]
    assert "Kopi" in str(told[-1].content) and "5.50" in str(told[-1].content)
    assert await ledger(uow, alice) == []


async def test_the_menu_undo_takes_back_the_newest_change_and_says_what(
    uow: UowFactory, alice: UserId
) -> None:
    agent = build(uow, scripted(log("4", "Kopi"), say("Logged."), log("12", "Lunch"), say("ok")))
    await agent.handle_text(alice, "kopi 4", "tg:1:1")
    await agent.handle_text(alice, "lunch 12", "tg:1:2")
    said = only(await agent.press(alice, "act:undo-last")).text
    assert "Lunch" in said and "12" in said
    assert await ledger(uow, alice) == [("out", Decimal("4"))]


def test_a_token_round_trips_and_stays_inside_telegrams_limit() -> None:
    scope = undo_scope.Scope((120, 121, 122, 125, 300))
    data = scope.data()
    assert data == "act:undo:r120-122,125,300"
    assert undo_scope.Scope.parse(data or "") == scope
    huge = undo_scope.Scope(tuple(range(1, 400, 2)))
    assert huge.data() is None  # too much to name: no button
    for bad in (
        "act:undo",
        "act:undo:",
        "act:undo:x1",
        "act:undo:r5-2",
        "act:undo:r1:r2",
        "qa:help",
    ):
        assert undo_scope.Scope.parse(bad) is None


async def test_recording_sees_only_this_contexts_revisions(
    uow: UowFactory, alice: UserId, engine: AsyncEngine
) -> None:
    def new(amount: str, merchant: str) -> tx_cases.NewTransaction:
        return tx_cases.NewTransaction(
            Direction.OUT, Money.of(amount, "SGD"), NOW, counterparty=merchant
        )

    with undo_scope.recording() as made:
        await tx_cases.log_transaction(uow(), alice, new("3", "Kopi"))
    await tx_cases.log_transaction(uow(), alice, new("4", "Tea"))  # outside: not recorded
    async with engine.connect() as db:
        rows = (await db.execute(select(transaction_revisions.c.id))).all()
    assert len(made) == 1 and len(rows) == 2 and made[0] in {r.id for r in rows}


async def test_the_web_chat_undo_is_for_its_own_reply(world: World) -> None:
    owner, _ = await owner_and_invite(world)
    world.model.script += [
        log("4", "Kopi"),
        say("Logged 4."),
        log("12", "Lunch"),
        say("Logged 12."),
    ]
    [first] = (await owner.send("POST", "/api/chat", {"message": "kopi 4"})).json()
    [second] = (await owner.send("POST", "/api/chat", {"message": "lunch 12"})).json()
    older, newer = undo_data(first), undo_data(second)
    assert older != newer

    [done] = (await owner.send("POST", "/api/chat/press", {"data": older})).json()
    assert "Kopi" in done["text"] and "Lunch" not in done["text"]
    left = (await owner.get("/api/transactions")).json()
    assert [t["counterparty"] for t in left["items"]] == ["Lunch"]
    [again] = (await owner.send("POST", "/api/chat/press", {"data": older})).json()
    assert again["text"] == "That is already undone."
    [stale] = (await owner.send("POST", "/api/chat/press", {"data": "act:undo"})).json()
    assert "older message" in stale["text"]
    assert (await owner.get("/api/transactions")).json()["total"] == 1
