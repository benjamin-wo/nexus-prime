"""Undo reverses the newest change of any kind, spaces included: "undo that" right after a change
to a space must not take back an older expense. Every name and figure here is made up."""

from datetime import datetime, timedelta
from uuid import UUID, uuid4

import pytest

from nexus.agent.tools import ToolContext, build_tools, run_tool
from nexus.application import gym as gym_cases
from nexus.application import spaces as space_cases
from nexus.application import transactions as tx_cases
from nexus.application import undo as undo_cases
from nexus.application import undo_scope
from nexus.application.features import SPACES, set_feature
from nexus.application.ports import LedgerQuery
from nexus.application.users import get_user
from nexus.domain.ledger import Direction, UserId
from nexus.domain.money import Money
from nexus.domain.spaces import TaskData
from tests.fakes import NOW, scripted
from tests.integration import test_space_tools as spaces_tests
from tests.integration.conftest import UowFactory
from tests.integration.test_space_tools import Seeded, agent, items_of, on, seed

pytestmark = pytest.mark.integration


class Clock:
    """The one time everything here is written at: the ledger's own and the chat's."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.now = NOW + timedelta(days=3)  # after the seeded space's own change expired
        for module in ("transactions", "undo"):
            monkeypatch.setattr(f"nexus.application.{module}.utcnow", lambda: self.now)

    def later(self, **by: float) -> datetime:
        self.now += timedelta(**by)
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    return Clock(monkeypatch)


async def spend(
    uow: UowFactory, user: UserId, clock: Clock, merchant: str, amount: str = "40"
) -> UUID:
    clock.later(minutes=5)
    tx = await tx_cases.log_transaction(
        uow(),
        user,
        tx_cases.NewTransaction(
            Direction.OUT, Money.of(amount, "SGD"), clock.now, counterparty=merchant
        ),
    )
    return tx.id


async def add_task(uow: UowFactory, user: UserId, mine: Seeded, clock: Clock, title: str) -> None:
    await space_cases.add_item(
        uow(), user, mine.id, {"kind": "task", "title": title}, op_id=uuid4(), now=clock.now
    )


async def link(
    uow: UowFactory, user: UserId, mine: Seeded, clock: Clock, tx: UUID, name: str
) -> None:
    raw = {"kind": "cost", "label": name, "linked": True, "transaction_id": str(tx)}
    await space_cases.add_item(uow(), user, mine.id, raw, op_id=uuid4(), now=clock.now)


async def tasks(uow: UowFactory, user: UserId, mine: Seeded) -> list[str]:
    return [
        i.data.title for i in await items_of(uow, user, mine.id) if isinstance(i.data, TaskData)
    ]


async def ledger_total(uow: UowFactory, user: UserId) -> int:
    return (await tx_cases.list_ledger(uow(), user, LedgerQuery())).total


async def say_undo(uow: UowFactory, user: UserId, clock: Clock) -> tuple[str, str | None]:
    """ "undo that", as the chat tool answers it."""
    spec = build_tools(lambda _: "", scripted())["undo_last_change"]
    ctx = ToolContext(await get_user(uow(), user), uow, clock.now)
    result = await run_tool(spec, ctx, {})
    return result.text, result.error


async def ready(uow: UowFactory, user: UserId, clock: Clock) -> Seeded:
    await on(uow, user)
    return await seed(uow, user)


async def test_undo_that_after_a_space_change_leaves_the_expense_alone(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    await spend(uow, alice, clock, "dinner with Sam", "88")
    clock.later(minutes=30)
    await add_task(uow, alice, mine, clock, "Print the bibs")
    text, error = await say_undo(uow, alice, clock)
    assert error is None and "Spring 5k" in text and "adding the task" in text
    assert await tasks(uow, alice, mine) == ["Book the venue"]
    assert await ledger_total(uow, alice) == 1  # the dinner is still there


async def test_undo_that_after_an_expense_still_takes_the_expense_back(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    clock.later(minutes=1)
    await add_task(uow, alice, mine, clock, "Print the bibs")
    await spend(uow, alice, clock, "dinner with Sam", "88")
    text, error = await say_undo(uow, alice, clock)
    assert error is None and text.startswith("Undid the last create")
    assert "Print the bibs" in await tasks(uow, alice, mine)


async def test_undo_that_after_bought_pork_takes_back_both_the_expense_and_its_link(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    await spend(uow, alice, clock, "an old dinner", "88")
    clock.later(minutes=30)
    pork = await spend(uow, alice, clock, "pork", "221")
    clock.later(seconds=4)  # the same reply: it logged, then linked
    await link(uow, alice, mine, clock, pork, "Pork")
    held = await items_of(uow, alice, mine.id)
    assert any(getattr(i.data, "transaction_id", None) == pork for i in held)
    text, error = await say_undo(uow, alice, clock)
    assert error is None and "adding the cost “Pork”" in text and "221.00 SGD pork" in text
    assert "Spring 5k" in text
    held = await items_of(uow, alice, mine.id)
    assert not any(getattr(i.data, "transaction_id", None) == pork for i in held)
    assert await ledger_total(uow, alice) == 1  # the pork is gone, the old dinner is not


async def test_the_changes_of_one_reply_are_undone_together_and_no_more(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    clock.later(minutes=10)
    await add_task(uow, alice, mine, clock, "Earlier")
    clock.later(minutes=10)
    await add_task(uow, alice, mine, clock, "One")
    clock.later(seconds=5)
    await add_task(uow, alice, mine, clock, "Two")
    clock.later(seconds=5)
    await add_task(uow, alice, mine, clock, "Three")
    text, error = await say_undo(uow, alice, clock)
    assert error is None
    assert await tasks(uow, alice, mine) == ["Book the venue", "Earlier"]
    assert all(word in text for word in ("task",))


async def test_changes_made_at_the_same_instant_are_undone_newest_first(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    clock.later(minutes=10)
    await add_task(uow, alice, mine, clock, "One")
    first = (await items_of(uow, alice, mine.id))[-1]
    await space_cases.update_item(
        uow(), alice, mine.id, first.id, {"title": "Uno"}, op_id=uuid4(), now=clock.now
    )  # the very same instant: still after the add
    _, error = await say_undo(uow, alice, clock)
    assert error is None and await tasks(uow, alice, mine) == ["Book the venue"]


async def test_a_newest_change_that_cannot_be_undone_changes_nothing_at_all(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    await spend(uow, alice, clock, "dinner with Sam", "88")
    clock.later(minutes=30)
    await add_task(uow, alice, mine, clock, "Print the bibs")
    added = (await items_of(uow, alice, mine.id))[-1]
    async with uow() as work:  # taken away some other way since
        await work.spaces.remove_item(alice, mine.id, added.id)
        await work.commit()
    text, error = await say_undo(uow, alice, clock)
    assert error is not None and "can't be undone now" in text and "Nothing was undone" in text
    assert await ledger_total(uow, alice) == 1  # not the dinner, which is older


async def test_a_user_without_spaces_undoes_their_money_as_before(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    await spend(uow, alice, clock, "dinner with Sam", "88")
    clock.later(minutes=30)
    await add_task(uow, alice, mine, clock, "Print the bibs")
    await set_feature(uow(), alice, SPACES, False, set_by="test", now=clock.now)
    text, error = await say_undo(uow, alice, clock)
    assert error is None and text.startswith("Undid the last create")
    assert await ledger_total(uow, alice) == 0
    assert "Print the bibs" in await tasks(uow, alice, mine)


async def test_a_used_or_expired_space_change_does_not_block_the_money(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    await spend(uow, alice, clock, "dinner with Sam", "88")
    clock.later(minutes=30)
    await add_task(uow, alice, mine, clock, "Print the bibs")
    token = await token_of_newest(uow, alice)
    await space_cases.undo(uow(), alice, token, now=clock.now)  # used, by its own button
    text, error = await say_undo(uow, alice, clock)
    assert error is None and text.startswith("Undid the last create")
    # An expired one: a day and more after the change.
    await spend(uow, alice, clock, "lunch", "12")
    clock.later(hours=1)
    await add_task(uow, alice, mine, clock, "Book a taxi")
    clock.later(hours=25)
    text, error = await say_undo(uow, alice, clock)
    assert error is None and text.startswith("Undid the last create")
    assert "Book a taxi" in await tasks(uow, alice, mine)


async def token_of_newest(uow: UowFactory, user: UserId) -> str:
    async with uow() as work:
        rows = await work.space_changes.open_since(user, NOW)
    return str(rows[0].id)


async def test_the_button_and_a_typed_undo_agree_with_the_chat_tool(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    await spend(uow, alice, clock, "dinner with Sam", "88")
    clock.later(minutes=30)
    await add_task(uow, alice, mine, clock, "Print the bibs")
    service = agent(uow, scripted(), scripted())
    service._clock = lambda: clock.now  # the one time everything here is written at
    replies = await service.quick_action(alice, "undo")
    assert "Spring 5k" in replies[0].text and "adding the task" in replies[0].text
    assert await ledger_total(uow, alice) == 1


async def test_undo_after_making_a_space_takes_the_space_away_and_not_the_expense(
    uow: UowFactory, alice: UserId, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    await on(uow, alice)
    await spend(uow, alice, clock, "dinner with Sam", "88")
    clock.later(minutes=30)
    monkeypatch.setattr(spaces_tests, "NOW", clock.now)  # the space is made now
    await seed(uow, alice)
    text, error = await say_undo(uow, alice, clock)
    assert error is None and "Spring 5k" in text
    assert await space_cases.list_spaces(uow(), alice, now=clock.now) == []
    assert await ledger_total(uow, alice) == 1


async def test_a_body_tracking_change_is_not_undone_after_health_consent_is_withdrawn(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    await spend(uow, alice, clock, "dinner with Sam", "88")
    await gym_cases.give_consent(uow(), alice, now=clock.now)
    clock.later(minutes=1)
    edit = space_cases.SpaceEdit(tracks_body=True)
    await space_cases.change_space(
        uow(), alice, mine.id, edit, op_id=uuid4(), version=None, now=clock.now
    )
    await gym_cases.withdraw_consent(uow(), alice)
    text, error = await say_undo(uow, alice, clock)
    assert error is not None and "Health agreement" in text
    assert await ledger_total(uow, alice) == 1  # and the dinner is still there


async def test_the_undo_button_under_a_reply_takes_the_space_change_not_the_expense(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    await spend(uow, alice, clock, "dinner with Sam", "88")
    clock.later(minutes=30)
    await add_task(uow, alice, mine, clock, "Print the bibs")
    service = agent(uow, scripted(), scripted())
    service._clock = lambda: clock.now
    replies = await service.press(alice, "act:undo-last")
    assert "adding the task" in replies[0].text and await ledger_total(uow, alice) == 1
    replies = await service.press(
        alice, "act:undo-last"
    )  # and the next one walks back to the money
    assert "dinner with Sam" in replies[0].text and await ledger_total(uow, alice) == 0


async def test_a_replys_undo_takes_back_its_expense_and_the_space_link_and_nothing_older(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    await spend(uow, alice, clock, "an old dinner", "88")
    clock.later(minutes=30)
    with undo_scope.recording() as made:
        pork = await spend(uow, alice, clock, "pork", "221")
    clock.later(seconds=4)  # the same reply: it logged, then linked
    await link(uow, alice, mine, clock, pork, "Pork")
    clock.later(minutes=2)
    await spend(uow, alice, clock, "a later lunch", "12")  # another reply, since

    scope = await undo_cases.open_scope(uow(), alice, made, None)
    assert scope is not None
    [result] = await undo_cases.undo_scope(uow(), alice, scope, now=clock.now)
    assert isinstance(result, undo_cases.SpaceUndo) and result.expense is not None
    assert "adding the cost “Pork”" in result.message() and "221.00 SGD pork" in result.message()
    held = await items_of(uow, alice, mine.id)
    assert not any(getattr(i.data, "transaction_id", None) == pork for i in held)
    assert await ledger_total(uow, alice) == 2  # the old dinner and the later lunch stay


async def test_a_spaces_own_undo_takes_back_only_its_change(
    uow: UowFactory, alice: UserId, clock: Clock
) -> None:
    mine = await ready(uow, alice, clock)
    clock.later(minutes=1)
    await add_task(uow, alice, mine, clock, "Print the bibs")
    first = await token_of_newest(uow, alice)
    clock.later(minutes=5)
    await add_task(uow, alice, mine, clock, "Book the band")
    await spend(uow, alice, clock, "dinner with Sam", "88")
    service = agent(uow, scripted(), scripted())
    service._clock = lambda: clock.now
    [said] = await service.press(alice, f"space:undo:{first}")
    assert said.text == "Undone."
    assert await tasks(uow, alice, mine) == ["Book the venue", "Book the band"]
    assert await ledger_total(uow, alice) == 1  # the money is not touched
    [again] = await service.press(alice, f"space:undo:{first}")  # a second tap
    assert await tasks(uow, alice, mine) == ["Book the venue", "Book the band"]
    assert again.text != "Undone."  # it says why nothing happened
