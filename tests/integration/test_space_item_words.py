"""The words of an item sent under another field name, and a list with one bad change in it
(a pretend-user test: a score and a lesson price were lost three times out of three because the
title came in ``name``, ``text`` or ``item``). Every name and figure is made up."""

from typing import Any

import pytest

from nexus.domain.ledger import UserId
from nexus.domain.spaces import MeasureData, NoteData, PersonData, ResultData, TaskData
from tests.integration.conftest import UowFactory
from tests.integration.test_space_tools import items_of, on, run, seed

pytestmark = pytest.mark.integration

FIELDS = ["title", "name", "item", "text", "value"]


async def send(uow: UowFactory, user: UserId, space: Any, *changes: dict[str, Any]) -> Any:
    args = {"space": str(space.id), "changes": list(changes)}
    return await run(uow, user, "update_space_items", args)


@pytest.mark.parametrize("field", FIELDS)
async def test_a_task_is_added_whichever_field_holds_its_words(
    uow: UowFactory, alice: UserId, field: str
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    change = {"action": "add", "kind": "task", field: "Order the fridge", "due": "2026-10-07"}
    text, error, buttons = await send(uow, alice, mine, change)
    assert error is None, text
    added = (await items_of(uow, alice, mine.id))[-1].data
    assert isinstance(added, TaskData) and added.title == "Order the fridge"
    assert buttons


@pytest.mark.parametrize("field", ["title", "name", "item", "text", "measure", "value"])
async def test_a_measure_is_added_whichever_field_holds_its_name(
    uow: UowFactory, alice: UserId, field: str
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    change = {"action": "add", "kind": "measure", field: "Mock test", "unit": "number"}
    text, error, _ = await send(uow, alice, mine, change | {"target": "90"})
    assert error is None, text
    added = (await items_of(uow, alice, mine.id))[-1].data
    assert isinstance(added, MeasureData) and added.label == "Mock test" and added.target == 90


@pytest.mark.parametrize("field", ["title", "name", "item", "text"])
async def test_a_person_and_a_note_are_added_whichever_field_holds_their_words(
    uow: UowFactory, alice: UserId, field: str
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    person = {"action": "add", "kind": "person", ("name" if field == "title" else field): "Tom"}
    text, error, _ = await send(uow, alice, mine, person)
    assert error is None, text
    note = {"action": "add", "kind": "note", ("text" if field == "title" else field): "Bring ice"}
    text, error, _ = await send(uow, alice, mine, note)
    assert error is None, text
    held = [i.data for i in await items_of(uow, alice, mine.id)]
    assert any(isinstance(d, PersonData) and d.name == "Tom" for d in held)
    assert any(isinstance(d, NoteData) and d.text == "Bring ice" for d in held)


async def test_the_same_words_in_two_fields_are_the_same_words(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    change = {"action": "add", "kind": "task", "name": "Buy ink", "text": "buy ink"}
    text, error, _ = await send(uow, alice, mine, change)
    assert error is None, text


async def test_different_words_in_two_fields_are_refused_and_say_what_to_send(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    change = {"action": "add", "kind": "task", "name": "Buy ink", "text": "Before Friday"}
    text, error, _ = await send(uow, alice, mine, change)
    assert error == "InvalidInput" and "title" in text and "name" in text and "text" in text
    assert len(await items_of(uow, alice, mine.id)) == 4  # nothing guessed


async def test_a_result_names_its_measure_in_item_or_title_too(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    for field in ("item", "title", "name"):
        change = {"action": "add", "kind": "result", field: "5k time", "value": "24:10"}
        text, error, _ = await send(uow, alice, mine, change)
        assert error is None, text
    results = [
        i.data for i in await items_of(uow, alice, mine.id) if isinstance(i.data, ResultData)
    ]
    assert len(results) == 3


@pytest.mark.parametrize(
    ("change", "must_say"),
    [
        ({"action": "add", "kind": "measure", "unit": "number"}, ["title"]),
        ({"action": "add", "kind": "measure", "title": "Mock test"}, ["unit", "number", "count"]),
        ({"action": "add", "kind": "task"}, ["title"]),
        ({"action": "add", "kind": "person"}, ["name"]),
        ({"action": "add", "kind": "note"}, ["text"]),
        ({"action": "add", "kind": "cost", "amount": "5"}, ["title"]),
        ({"action": "add", "kind": "result", "value": "5"}, ["measure"]),
    ],
)
async def test_a_refusal_says_the_field_to_send(
    uow: UowFactory, alice: UserId, change: dict[str, Any], must_say: list[str]
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    text, error, _ = await send(uow, alice, mine, change)
    assert error == "InvalidInput"
    assert all(f"`{w}`" in text or w in text for w in must_say), text
    assert "`" in text  # names the field in code style, so it can be copied


async def test_a_measure_and_its_first_result_go_in_together(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    measure = {"action": "add", "kind": "measure", "name": "Mock test", "unit": "number"}
    first = {"action": "add", "kind": "result", "measure": "Mock test", "value": "58"}
    text, error, _ = await send(uow, alice, mine, measure | {"target": "90"}, first)
    assert error is None and "58" in text, text
    held = [i.data for i in await items_of(uow, alice, mine.id)]
    assert [d.value for d in held if isinstance(d, ResultData)] == [58]


async def test_one_bad_change_does_not_lose_the_good_ones_after_it(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    changes = [
        {"action": "add", "kind": "task", "title": "Call Ah Seng"},
        {"action": "add", "kind": "task", "name": "Buy ink", "text": "Before Friday"},  # ambiguous
        {"action": "add", "kind": "note", "text": "Lessons are 25 USD each"},
    ]
    text, error, buttons = await send(uow, alice, mine, *changes)
    assert error is None and buttons
    held = [i.data for i in await items_of(uow, alice, mine.id)]
    assert any(isinstance(d, TaskData) and d.title == "Call Ah Seng" for d in held)
    assert any(isinstance(d, NoteData) and "25 USD" in d.text for d in held)
    assert not any(isinstance(d, TaskData) and d.title == "Buy ink" for d in held)
    # The reply says which change was not saved and why, so Prime can tell the user the truth.
    assert "Change 2 was refused" in text and "was not saved" in text
    assert "Change 3" not in text
    assert "Say plainly" in text or "tell the user" in text.lower()


async def test_every_change_refused_is_an_error_naming_each(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    changes = [{"action": "add", "kind": "task"}, {"action": "add", "kind": "note"}]
    text, error, buttons = await send(uow, alice, mine, *changes)
    assert error == "InvalidInput" and not buttons
    assert "Change 1 was refused" in text and "Change 2 was refused" in text
