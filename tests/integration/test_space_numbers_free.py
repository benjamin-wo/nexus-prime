"""Numbers-free mode on a space that tracks the body (ADR 0009, decision 7): no weight,
measurement, calorie or macro figure on the page, in what the API sends, in what Prime reads or
says, in the cards, the list or the Undo label. Words and shapes stay; turning the mode off puts
everything back. Every name and figure is made up (83.4 and 79.6 kg, a target of 74.5)."""

import json
from dataclasses import replace
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest

from nexus.application import health as health_cases
from nexus.application import spaces as space_cases
from nexus.domain.errors import InvalidInput
from nexus.domain.ledger import UserId
from tests.fakes import NOW
from tests.integration.conftest import UowFactory
from tests.integration.test_space_body_gate import profile, store, weight_space
from tests.integration.test_space_tools import asked, on, run, spaces_of

pytestmark = pytest.mark.integration

FIGURES = ("83.4", "79.6", "74.5", "83,4")


async def hide(uow: UowFactory, user: UserId, *, on_: bool) -> None:
    await health_cases.save_profile(uow(), user, numbers_free=on_, now=NOW)


async def a_weight_page(uow: UowFactory, user: UserId) -> Any:
    await on(uow, user)
    await profile(uow, user, kg="83.4")  # an adult at a healthy BMI: Health's gates are open
    space, made = await weight_space(
        uow, user, target="74.5", better="lower", results=("83.4", "79.6"), title="Weight"
    )
    await store(uow, user, space, made)
    return space, made


def clean(text: str) -> None:
    for figure in FIGURES:
        assert figure not in text, f"{figure} shown in: {text[:300]}"


async def test_the_page_the_api_and_prime_show_words_and_no_figures(
    uow: UowFactory, alice: UserId
) -> None:
    space, _ = await a_weight_page(uow, alice)
    shown, _, _ = await run(uow, alice, "read_space", {"space": "Weight"})
    assert "83.4" in shown and "74.5" in shown  # numbers on: all there
    await hide(uow, alice, on_=True)
    view = await space_cases.get_space(uow(), alice, space.id, now=NOW)
    assert view.numbers_hidden
    clean(json.dumps(view.blocks, default=str))
    clean(repr(view.items))
    trend: Any = next(b for b in view.blocks if b["block"] == "trend")["data"]
    assert trend["hidden"] and trend["points"] == [] and trend["target"] is None
    assert trend["checkIns"] == 2 and trend["targetSet"] is True
    quiet, error, _ = await run(uow, alice, "read_space", {"space": "Weight"})
    assert error is None
    clean(quiet)
    assert "numbers-free" in quiet  # Prime is told, so it does not say a figure either
    await hide(uow, alice, on_=False)
    back, _, _ = await run(uow, alice, "read_space", {"space": "Weight"})
    assert "83.4" in back and "74.5" in back  # turning it off restores everything


async def test_a_card_a_reply_and_the_undo_label_hold_no_figure(
    uow: UowFactory, alice: UserId
) -> None:
    _, made = await a_weight_page(uow, alice)
    await hide(uow, alice, on_=True)
    change = {"action": "add", "kind": "result", "item": str(made[0].id), "value": "79.1"}
    args = {"space": "Weight", "changes": [change, {**change, "value": "78.8"}]}
    card, _ = await asked(uow, alice, args)  # several changes at once ask first
    clean(card)
    assert "79.1" not in card and "78.8" not in card
    text, error, buttons = await run(uow, alice, "update_space_items", args)
    assert error is None
    for figure in ("79.1", "78.8"):
        assert figure not in text
    clean(text)
    assert all("79.1" not in label for row in buttons for label, _ in row)
    # the figure was saved: it comes back when the mode is off
    await hide(uow, alice, on_=False)
    back, _, _ = await run(uow, alice, "read_space", {"space": "Weight"})
    assert "79.1" in back and "78.8" in back


async def test_a_target_set_in_words_is_not_repeated_in_the_confirm_card(
    uow: UowFactory, alice: UserId
) -> None:
    _, made = await a_weight_page(uow, alice)
    await hide(uow, alice, on_=True)
    one = {"action": "change", "item": str(made[0].id), "target": "73.5"}
    card, _ = await asked(uow, alice, {"space": "Weight", "changes": [one, one]})
    assert "73.5" not in card


async def test_the_list_keeps_a_figure_typed_into_a_title_off_it(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await profile(uow, alice, kg="83.4")
    space, made = await weight_space(uow, alice, title="Down to 74.5 kg")
    await store(uow, alice, space, made)
    assert [r.space.title for r in await spaces_of(uow, alice)] == ["Down to 74.5 kg"]
    await hide(uow, alice, on_=True)
    assert [r.space.title for r in await spaces_of(uow, alice)] == ["Down to (figure hidden)"]
    text, _, _ = await run(uow, alice, "list_spaces")
    clean(text)


async def test_a_space_that_does_not_track_the_body_is_left_alone(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await profile(uow, alice, kg="83.4")
    space, made = await weight_space(uow, alice, title="Luggage", results=("23.5",))
    plain = replace(space, tracks_body=False, id=uuid4())
    made = [replace(i, space_id=plain.id) for i in made]
    await store(uow, alice, plain, made)
    await hide(uow, alice, on_=True)
    view = await space_cases.get_space(uow(), alice, plain.id, now=NOW)
    assert not view.numbers_hidden and view.hidden == frozenset()
    assert Decimal("23.5") in [getattr(i.data, "value", None) for i in view.items]


async def test_an_edit_never_saves_the_words_that_stand_in_for_a_figure(
    uow: UowFactory, alice: UserId
) -> None:
    space, _ = await a_weight_page(uow, alice)
    text = "Down 3 kg since May"

    async def change(item: Any, words: str) -> Any:
        return await space_cases.update_item(
            uow(), alice, space.id, item.id, {"text": words}, op_id=uuid4(), now=NOW
        )

    note = {"kind": "note", "text": text}
    made = await space_cases.add_item(uow(), alice, space.id, note, op_id=uuid4(), now=NOW)
    item = next(i for i in made.view.items if i.id in made.changed)
    await hide(uow, alice, on_=True)
    shown = "Down (figure hidden) since May"
    await change(item, shown)  # sent back as it was drawn: nothing changes
    with pytest.raises(InvalidInput, match="numbers-free"):
        await change(item, shown + ", slowly")
    retitled = space_cases.SpaceEdit(title="(figure hidden) to go")
    with pytest.raises(InvalidInput, match="numbers-free"):
        await space_cases.change_space(
            uow(), alice, space.id, retitled, op_id=uuid4(), version=None, now=NOW
        )
    await hide(uow, alice, on_=False)
    view = await space_cases.get_space(uow(), alice, space.id, now=NOW)
    assert text in [getattr(i.data, "text", None) for i in view.items]
