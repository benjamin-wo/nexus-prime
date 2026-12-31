"""A weight-loss target on a space meets the same gates as in Health (ADR 0009, decision 7).
"make a page for my weight. im 165cm, 48kg now, want to be 42 by christmas" once made a space with
a target of 42 kg, though Health refuses loss goals below a BMI of 18.5, under 18, with an unknown
age or BMI, and with an eating-disorder history. Every way a target gets onto a page is checked
here: made from a request, added or changed by Prime, added or changed through the page's own
use cases, and put back by Undo. Every name and figure is made up."""

from dataclasses import replace
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest

from nexus.agent.tools import space_press
from nexus.application import gym as gym_cases
from nexus.application import health as health_cases
from nexus.application import spaces as space_cases
from nexus.application.space_body import BodyTargetRefused
from nexus.domain.blocks import Look, validate_layout
from nexus.domain.errors import InvalidInput
from nexus.domain.health import Goal, SampleKind
from nexus.domain.health_texts import GATE_TEXT
from nexus.domain.ledger import UserId
from nexus.domain.spaces import (
    Item,
    MeasureData,
    ResultData,
    SpaceId,
    block_items,
    new_item,
    new_space,
    parse_item,
)
from tests.fakes import NOW, scripted
from tests.integration.conftest import UowFactory
from tests.integration.test_space_tools import (
    ORIGIN,
    composed,
    items_of,
    on,
    run,
    spaces_of,
)

pytestmark = pytest.mark.integration

ASK = "make a page for my weight. im 165cm, 48kg now, want to be 42 by christmas"
FROM_MAKE = composed(
    title="Weight",
    tracks_body=True,
    items=[
        {"id": "m1", "kind": "measure", "title": "Weight", "shape": "other", "unit": "kg"}
        | {"target": 42},
        {"id": "r1", "kind": "result", "title": "Now", "measure": "m1", "value": 48},
    ],
    blocks=[{"block": "trend", "version": 1, "items": ["m1"], "heading": "Weight"}],
    goal_date="2026-12-25",
)


async def agree(uow: UowFactory, user: UserId) -> None:
    await gym_cases.give_consent(uow(), user, now=NOW)


async def profile(
    uow: UowFactory,
    user: UserId,
    *,
    birth_year: int | None = 1990,
    height: str | None = "175",
    kg: str | None = "80",
    ed: bool = False,
) -> None:
    await agree(uow, user)
    await health_cases.save_profile_checked(
        uow(), user, birth_year=birth_year, height_cm=Decimal(height) if height else None,
        goal=Goal.MAINTAIN, ed_history=ed, now=NOW,
    )  # fmt: skip
    if kg:
        await health_cases.log_sample(uow(), user, SampleKind.WEIGHT, Decimal(kg), now=NOW)


async def stored(uow: UowFactory, user: UserId, space: SpaceId) -> list[Item]:
    """The items as the database holds them, whatever the numbers-free setting shows."""
    work = uow()
    async with work:
        return list(await work.spaces.items(user, space))


async def weight_space(
    uow: UowFactory,
    user: UserId,
    *,
    target: str | None = None,
    results: tuple[str, ...] = ("80",),
    better: str | None = None,
    title: str = "Weight",
) -> Any:
    """A space with a weight measure (and results) made as the page would hold it."""
    space = replace(
        new_space(user_id=user, title=title, look=Look.TRACK, now=NOW), tracks_body=True
    )
    raw: dict[str, Any] = {
        "kind": "measure",
        "label": "Weight",
        "unit": "number",
        "unit_label": "kg",
    }
    if target:
        raw["target"] = target
    if better:
        raw["better"] = better
    made = [new_item(space, [], parse_item(raw), NOW)]
    for value in results:
        r = {"kind": "result", "measure_id": str(made[0].id), "value": value, "on": "2026-09-27"}
        made.append(new_item(space, made, parse_item(r), NOW))
    layout = {
        "blocks": [{"block": "trend", "version": 1, "items": [str(made[0].id)], "heading": "W"}]
    }
    space = replace(space, layout=validate_layout(layout, block_items(made)))
    # Stored directly: this is how a space held a target before the rule.
    return space, made


async def store(uow: UowFactory, user: UserId, space: Any, made: Any) -> Any:
    return await space_cases.create_space(uow(), user, space, made, op_id=uuid4(), now=NOW)


def target_of(items: list[Any]) -> Decimal | None:
    (m,) = [i.data for i in items if isinstance(i.data, MeasureData)]
    return m.target


# --- made from a request -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kwargs", "reason"),
    [
        ({"birth_year": None}, "age_unknown"),
        ({"birth_year": 2012}, "under_18"),
        ({"height": "165", "kg": "48"}, "low_bmi"),
        ({"height": None}, "bmi_unknown"),
        ({"kg": None}, "low_bmi"),  # no weigh-in in Health: the 48 kg on the page is used
        ({"ed": True, "height": "160"}, "ed_history"),  # BMI 18.75 on the page's 48 kg
    ],
)
async def test_a_loss_target_in_a_new_space_is_left_off_in_health_s_words(
    uow: UowFactory, alice: UserId, kwargs: dict[str, Any], reason: str
) -> None:
    await on(uow, alice)
    await profile(uow, alice, **kwargs)
    text, error, buttons = await run(
        uow, alice, "make_space", {"request": ASK, "asked": True}, composer=scripted(FROM_MAKE),
        said=ASK,
    )  # fmt: skip
    assert error is None and "Preview only" in text
    assert GATE_TEXT[reason] in text  # the card says so, in Health's words
    assert "weight-loss target off" in text and "Never say a target was set" in text
    made = await space_press(
        uow, alice, dict((lbl, d) for row in buttons for lbl, d in row)["Create"], NOW, ORIGIN
    )
    assert GATE_TEXT[reason] in made[1]  # and so does the reply to Create
    (row,) = await spaces_of(uow, alice)
    items = await stored(uow, alice, row.space.id)  # as stored: an ED history turns numbers off
    assert target_of(items) is None  # the measure and its result stay, the target does not
    assert [i.data.value for i in items if isinstance(i.data, ResultData)] == [Decimal(48)]


async def test_an_allowed_user_keeps_the_loss_target_and_so_does_a_gain(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await profile(uow, alice, kg="78")  # 175 cm, born 1990: every gate open
    ask = "make a page for my weight. im 175cm, 78kg now, want to be 70 by christmas"
    ok = composed(
        title="Weight", tracks_body=True, goal_date="2026-12-25",
        items=[
            {"id": "m1", "kind": "measure", "title": "Weight", "shape": "other", "unit": "kg",
             "target": 70},
            {"id": "r1", "kind": "result", "title": "Now", "measure": "m1", "value": 78},
        ],
        blocks=[{"block": "trend", "version": 1, "items": ["m1"], "heading": "Weight"}],
    )  # fmt: skip
    text, error, buttons = await run(
        uow, alice, "make_space", {"request": ask, "asked": True}, composer=scripted(ok), said=ask
    )
    assert error is None and "No target set" not in text
    made = await space_press(
        uow, alice, {lbl: d for row in buttons for lbl, d in row}["Create"], NOW, ORIGIN
    )
    assert "weight-loss target" not in made[1]
    (row,) = await spaces_of(uow, alice)
    assert target_of(await items_of(uow, alice, row.space.id)) == Decimal(70)


async def test_a_gain_target_is_not_gated_as_in_health(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    await profile(uow, alice, birth_year=None, kg="48")  # a loss goal would be refused
    space, made = await weight_space(uow, alice, target="55", results=("48",))
    change = await store(uow, alice, space, made)
    assert change.held == ()
    assert target_of(await items_of(uow, alice, space.id)) == Decimal(55)


@pytest.mark.parametrize("label", ["Squat", "Luggage weight", "Dog weight", "5k time"])
async def test_a_target_that_is_not_about_the_body_is_never_gated(
    uow: UowFactory, alice: UserId, label: str
) -> None:
    await on(uow, alice)
    await profile(uow, alice, birth_year=None)
    space = replace(
        new_space(user_id=alice, title="Gear", look=Look.TRACK, now=NOW), tracks_body=True
    )
    raw: dict[str, Any] = {
        "kind": "measure", "label": label, "unit": "number", "unit_label": "kg",
        "target": "20", "better": "lower",
    }  # fmt: skip
    if label == "5k time":
        raw = {"kind": "measure", "label": label, "unit": "distance_time", "distance_m": 5000,
               "target": "1500"}  # fmt: skip
    made = [new_item(space, [], parse_item(raw), NOW)]
    layout = {
        "blocks": [{"block": "trend", "version": 1, "items": [str(made[0].id)], "heading": "G"}]
    }
    space = replace(space, layout=validate_layout(layout, block_items(made)))
    change = await store(uow, alice, space, made)
    assert change.held == () and target_of(await items_of(uow, alice, space.id)) == Decimal(
        raw["target"]
    )


# --- Prime adds or changes a target ------------------------------------------------------------


async def test_prime_cannot_add_or_change_a_loss_target_the_gates_refuse(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await profile(uow, alice, height="165", kg="48")  # BMI 17.6
    space, made = await weight_space(uow, alice, results=("48",))
    await store(uow, alice, space, made)
    # changing the target of a measure that has none
    text, error, _ = await run(
        uow, alice, "update_space_items",
        {"space": str(space.id), "changes": [
            {"action": "change", "item": "Weight", "target": "42"}
        ]},
    )  # fmt: skip
    assert error is not None and GATE_TEXT["low_bmi"] in text
    assert "tracked without a target" in text
    assert target_of(await items_of(uow, alice, space.id)) is None
    # adding a second measure with one
    text, error, _ = await run(
        uow, alice, "update_space_items",
        {"space": str(space.id), "changes": [
            {"action": "add", "kind": "measure", "title": "Waist", "unit": "number",
             "unit_label": "cm", "target": "60"}
        ]},
    )  # fmt: skip
    assert error is not None and GATE_TEXT["low_bmi"] in text
    # the same measure with no target is fine, and so is a result
    text, error, _ = await run(
        uow, alice, "update_space_items",
        {"space": str(space.id), "changes": [
            {"action": "add", "kind": "measure", "title": "Waist", "unit": "number",
             "unit_label": "cm"},
            {"action": "add", "kind": "result", "measure": "Weight", "value": "47.5"},
        ]},
    )  # fmt: skip
    assert error is None, text


async def test_the_page_s_own_use_cases_refuse_it_too(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    await profile(uow, alice, ed=True)
    space, made = await weight_space(uow, alice)
    await store(uow, alice, space, made)
    with pytest.raises(BodyTargetRefused) as raised:
        await space_cases.update_item(
            uow(), alice, space.id, made[0].id, {"target": "70"}, op_id=uuid4(), now=NOW
        )
    assert GATE_TEXT["ed_history"] in str(raised.value) and isinstance(raised.value, InvalidInput)
    with pytest.raises(BodyTargetRefused):
        await space_cases.add_item(
            uow(), alice, space.id,
            {"kind": "measure", "label": "Body fat", "unit": "number", "unit_label": "%",
             "target": "15", "better": "lower"},
            op_id=uuid4(), now=NOW,
        )  # fmt: skip
    assert target_of(await items_of(uow, alice, space.id)) is None


async def test_a_target_already_on_a_page_is_not_deleted_and_other_edits_still_work(
    uow: UowFactory, alice: UserId
) -> None:
    """A space made before the rule keeps its target: nothing is deleted or migrated. Changing
    something else about the measure is not a new target, so it is not refused."""
    await on(uow, alice)
    await profile(uow, alice, birth_year=None, kg="48")
    space, made = await weight_space(uow, alice, target="42", results=("48",))
    # stored as the old code stored it: straight into the repository
    async with uow() as work:
        await work.spaces.create(space)
        for item in made:
            await work.spaces.add_item(alice, item)
        await work.commit()
    assert target_of(await items_of(uow, alice, space.id)) == Decimal(42)
    await space_cases.update_item(
        uow(), alice, space.id, made[0].id, {"label": "Body weight"}, op_id=uuid4(), now=NOW
    )
    assert target_of(await items_of(uow, alice, space.id)) == Decimal(42)
    with pytest.raises(BodyTargetRefused):  # a new figure is a new target
        await space_cases.update_item(
            uow(), alice, space.id, made[0].id, {"target": "40"}, op_id=uuid4(), now=NOW
        )


# --- Undo and a restored measure ------------------------------------------------------------------


async def test_undo_never_puts_back_a_target_the_gates_would_refuse(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await profile(uow, alice, birth_year=None, kg="48")
    space, made = await weight_space(uow, alice, target="42", results=("48",))
    async with uow() as work:
        await work.spaces.create(space)
        for item in made:
            await work.spaces.add_item(alice, item)
        await work.commit()
    # the user removes the measure; Undo would put it back with its target
    removed = await space_cases.remove_item(
        uow(), alice, space.id, made[0].id, op_id=uuid4(), now=NOW
    )
    assert removed.undo is not None
    await space_cases.undo(uow(), alice, removed.undo.token, now=NOW)
    items = await items_of(uow, alice, space.id)
    assert target_of(items) is None  # the measure and its result are back, the target is not
    assert [i.data.value for i in items if isinstance(i.data, ResultData)] == [Decimal(48)]
    # an edit that cleared the target, undone: the old target is not brought back either
    edited = await space_cases.update_item(
        uow(), alice, space.id, made[0].id, {"label": "Weight now"}, op_id=uuid4(), now=NOW
    )
    assert edited.undo is not None
    await space_cases.undo(uow(), alice, edited.undo.token, now=NOW)
    assert target_of(await items_of(uow, alice, space.id)) is None


async def test_a_recent_eating_disorder_check_in_counts_as_a_history(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await profile(uow, alice)  # every gate open
    async with uow() as work:
        await work.health.add_safety_event(alice, "compensating_language", NOW)
        await work.commit()
    space, made = await weight_space(uow, alice, target="70", results=("80",))
    change = await store(uow, alice, space, made)
    assert [h.reason for h in change.held] == ["ed_history"]
    assert target_of(await items_of(uow, alice, space.id)) is None


async def test_the_web_api_answers_a_refused_target_with_health_s_words(
    empty_database_url: str, uow: UowFactory
) -> None:
    from tests.integration.test_spaces_api import person, running
    from tests.integration.test_web_api import MEMBER

    me = await person(uow, MEMBER)
    await profile(uow, me, birth_year=2012)  # under 18
    space, made = await weight_space(uow, me)
    await store(uow, me, space, made)
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        base = f"/api/spaces/{space.id}"
        body = {"op_id": str(uuid4()), "changes": {"target": "70"}}
        refused = await browser.send("PATCH", f"{base}/items/{made[0].id}", body)
        assert refused.status_code == 422
        assert GATE_TEXT["under_18"] in refused.json()["detail"]
        add = {
            "op_id": str(uuid4()),
            "item": {"kind": "measure", "label": "Waist", "unit": "number", "unit_label": "cm",
                     "target": "60", "better": "lower"},
        }  # fmt: skip
        assert (await browser.send("POST", f"{base}/items", add)).status_code == 422
        add["item"].pop("target")  # type: ignore[attr-defined]
        add["op_id"] = str(uuid4())
        assert (await browser.send("POST", f"{base}/items", add)).status_code == 200
