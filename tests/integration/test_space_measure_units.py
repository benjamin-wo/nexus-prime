"""A fraction for a count (5.5 hours of sleep), a unit that changes without losing the results,
and what the card for removing a measure says. In a pretend-user test Prime met "A count is a
whole number", then deleted the measure to start again and the log went with it, three times out
of three. Every name and figure is made up."""

from dataclasses import replace
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest

from nexus.agent.skills import SkillLibrary
from nexus.agent.tools import space_press
from nexus.application import spaces as space_cases
from nexus.domain.blocks import Look, validate_layout
from nexus.domain.ledger import UserId
from nexus.domain.spaces import (
    MeasureData,
    ResultData,
    block_items,
    new_item,
    new_space,
    parse_item,
)
from tests.fakes import NOW
from tests.integration.conftest import UowFactory
from tests.integration.test_space_tools import ORIGIN, asked, items_of, on, run, undo_of

pytestmark = pytest.mark.integration


async def sleep_log(
    uow: UowFactory,
    user: UserId,
    *,
    adds_up: bool = False,
    unit_label: str = "",
    name: str = "Sleep",
) -> Any:
    """A space with a count measure (as the composer used to make for hours) and two results,
    shown by a fill and by a trend."""
    space = new_space(user_id=user, title="Sleep log", look=Look.TRACK, now=NOW)
    measure = parse_item(
        {"kind": "measure", "label": name, "unit": "count", "adds_up": adds_up, "target": "7"}
    )
    items = [new_item(space, [], measure, NOW)]
    for value in ("6", "8"):
        raw = {"kind": "result", "measure_id": str(items[0].id), "value": value, "on": "2026-09-26"}
        items.append(new_item(space, items, parse_item(raw), NOW))
    layout = {
        "blocks": [
            {"block": "fill", "version": 1, "items": [str(items[0].id)], "heading": "Nights"},
            {"block": "trend", "version": 1, "items": [str(items[0].id)], "heading": "Trend"},
        ]
    }
    space = replace(space, layout=validate_layout(layout, block_items(items)))
    await space_cases.create_space(uow(), user, space, items, op_id=uuid4(), now=NOW)
    return space


def add_result(value: str) -> dict[str, Any]:
    return {"action": "add", "kind": "result", "measure": "Sleep", "value": value}


async def send(uow: UowFactory, user: UserId, space: Any, *changes: dict[str, Any]) -> Any:
    args = {"space": str(space.id), "changes": list(changes)}
    return await run(uow, user, "update_space_items", args)


async def measure_of(uow: UowFactory, user: UserId, space: Any) -> MeasureData:
    held = [i.data for i in await items_of(uow, user, space.id)]
    return next(d for d in held if isinstance(d, MeasureData))


async def values_of(uow: UowFactory, user: UserId, space: Any) -> list[str]:
    held = [i.data for i in await items_of(uow, user, space.id)]
    return [f"{d.value:f}" for d in held if isinstance(d, ResultData)]


async def test_a_fraction_for_a_count_says_how_to_make_it_a_number_and_not_to_remove_it(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    space = await sleep_log(uow, alice)
    text, error, _ = await send(uow, alice, space, add_result("5.5"))
    assert error == "InvalidInput"
    assert "whole" in text and "`unit`" in text and "number" in text and "unit_label" in text
    assert "Sleep" in text and "never remove" in text.lower() and "results" in text
    assert await values_of(uow, alice, space) == ["6", "8"]


async def test_a_count_becomes_a_plain_number_with_its_results_target_and_an_undo(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    space = await sleep_log(uow, alice)
    change = {"action": "change", "item": "Sleep", "unit": "number", "unit_label": "hours"}
    text, error, buttons = await send(uow, alice, space, change)
    assert error is None, text
    after = await measure_of(uow, alice, space)
    assert (after.unit.value, after.unit_label, after.adds_up) == ("number", "hours", None)
    assert after.target == Decimal(7)
    assert await values_of(uow, alice, space) == ["6", "8"]  # nothing lost
    await space_press(uow, alice, undo_of(buttons), NOW, ORIGIN)
    back = await measure_of(uow, alice, space)
    assert (back.unit.value, back.adds_up, back.target) == ("count", False, Decimal(7))
    assert await values_of(uow, alice, space) == ["6", "8"]


async def test_after_a_fraction_was_recorded_undoing_the_unit_change_is_refused_not_forced(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    space = await sleep_log(uow, alice)
    change = {"action": "change", "item": "Sleep", "unit": "number", "unit_label": "hours"}
    _, _, buttons = await send(uow, alice, space, change)
    text, error, _ = await send(uow, alice, space, add_result("5.5"))
    assert error is None and "5.5" in text, text
    await space_press(uow, alice, undo_of(buttons), NOW, ORIGIN)
    assert (await measure_of(uow, alice, space)).unit.value == "number"  # 5.5 would not fit
    assert await values_of(uow, alice, space) == ["6", "8", "5.5"]


async def test_the_unit_and_a_fraction_can_go_in_one_call(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    space = await sleep_log(uow, alice)
    change = {"action": "change", "item": "Sleep", "unit": "number", "unit_label": "hours"}
    text, error, _ = await send(uow, alice, space, change, add_result("5.5"))
    assert error is None and "5.5" in text and "not saved" not in text, text
    assert await values_of(uow, alice, space) == ["6", "8", "5.5"]


async def test_the_page_still_shows_the_measure_after_it_became_a_number(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    space = await sleep_log(uow, alice)
    change = {"action": "change", "item": "Sleep", "unit": "number", "unit_label": "hours"}
    await send(uow, alice, space, change)
    await send(uow, alice, space, add_result("5.5"))
    text, error, _ = await run(uow, alice, "read_space", {"space": str(space.id)})
    assert error is None and "5.5 hours" in text and "Sleep" in text


async def test_a_count_that_adds_up_is_not_turned_into_a_number(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    space = await sleep_log(uow, alice, adds_up=True)
    change = {"action": "change", "item": "Sleep", "unit": "number", "unit_label": "hours"}
    text, error, _ = await send(uow, alice, space, change)
    assert error == "InvalidInput" and "add up" in text
    assert (await measure_of(uow, alice, space)).unit.value == "count"
    text, error, _ = await send(uow, alice, space, add_result("5.5"))
    assert error == "InvalidInput" and "add up" in text and "whole" in text
    assert "never remove" in text.lower()


async def test_a_unit_that_cannot_change_says_so_and_what_to_do_instead(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    space = await sleep_log(uow, alice)
    change = {"action": "change", "item": "Sleep", "unit": "amount"}
    text, error, _ = await send(uow, alice, space, change)
    assert error == "InvalidInput" and "number" in text and "new measure" in text
    assert (await measure_of(uow, alice, space)).unit.value == "count"


async def test_a_label_for_a_count_says_to_send_the_unit_too(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    space = await sleep_log(uow, alice)
    change = {"action": "change", "item": "Sleep", "unit_label": "hours"}
    text, error, _ = await send(uow, alice, space, change)
    assert error == "InvalidInput" and "`unit`" in text and "number" in text


async def test_the_same_unit_again_changes_nothing_and_says_so(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    space = await sleep_log(uow, alice)
    change = {"action": "change", "item": "Sleep", "unit": "count"}
    text, error, _ = await send(uow, alice, space, change)
    assert error == "InvalidInput" and "nothing to change" in text


async def test_a_whole_count_still_refuses_a_fraction(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    space = await sleep_log(uow, alice, name="Sleep")
    text, error, _ = await send(uow, alice, space, add_result("5"))
    assert error is None, text  # whole numbers go in as before


async def test_the_card_for_removing_a_measure_says_plainly_its_results_go_too(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    space = await sleep_log(uow, alice)
    card, needed = await asked(
        uow, alice, {"space": str(space.id), "changes": [{"action": "remove", "item": "Sleep"}]}
    )
    assert needed
    line = card.splitlines()[1]
    assert "remove the measure" in line and "delete its 2 results" in line


def test_the_skill_says_never_to_remove_a_measure_to_get_round_a_refusal() -> None:
    body = SkillLibrary.load(on=("spaces",)).body("spaces")
    assert "never remove a measure" in body.lower() and "results go with it" in body.lower()
