"""A planned cost and its payments through the real use cases and the web API (ADR 0009), against
a real Postgres: the deposit on a quote and a running category stay planned, "left" is right at
every moment, a removed plan leaves its payments standing, and Undo puts every change back
exactly. Every name and figure here is made up."""

from typing import Any, cast
from uuid import UUID, uuid4

import pytest

from nexus.application import spaces as space_cases
from nexus.application import transactions as tx_cases
from nexus.domain.errors import Conflict, InvalidInput
from nexus.domain.ledger import UserId
from nexus.domain.money import Money
from nexus.domain.spaces import SpaceId
from tests.integration.conftest import UowFactory
from tests.integration.test_spaces_api import (
    NOW,
    DraftItem,
    make_space,
    op,
    person,
    running,
    sid,
    spend,
)
from tests.integration.test_web_api import MEMBER

pytestmark = pytest.mark.integration

QUOTE = {"kind": "cost", "label": "Ah Seng quote", "amount": "28000", "currency": "SGD"}


async def renovation(uow: UowFactory, me: UserId) -> tuple[SpaceId, UUID]:
    """A space with a 30,000 budget and the planned quote; its id and the quote's."""
    layout = {"blocks": [{"block": "layers", "version": 1, "heading": "Costs"}]}
    made = await make_space(
        uow,
        me,
        "Kitchen renovation",
        [DraftItem("q", QUOTE)],
        layout,
        budget=Money.of("30000", "SGD"),
    )
    return sid(made), made.view.items[0].id


async def pay(
    uow: UowFactory, me: UserId, space: SpaceId, plan: UUID, amount: str, label: str = "Payment"
) -> space_cases.Change:
    tx = await spend(uow, me, amount)
    raw = {
        "kind": "cost",
        "label": label,
        "linked": True,
        "transaction_id": str(tx),
        "pays": str(plan),
    }
    return await space_cases.add_item(uow(), me, space, raw, op_id=uuid4(), now=NOW)


def layer(view: space_cases.SpaceView) -> dict[str, Any]:
    [block] = [b for b in view.blocks if b["block"] == "layers"]
    return cast(dict[str, Any], block["data"])


async def test_a_deposit_leaves_the_quote_planned_and_left_is_right_at_every_moment(
    uow: UowFactory,
) -> None:
    me = await person(uow, MEMBER)
    space, quote = await renovation(uow, me)
    first = await pay(uow, me, space, quote, "2800", "Deposit")
    data = layer(first.view)
    assert (data["total"]["text"], data["paid"]["text"], data["toPay"]["text"]) == (
        "28,000.00 SGD",
        "2,800.00 SGD",
        "25,200.00 SGD",
    )
    assert data["left"]["text"] == "2,000.00 SGD left"  # not 27,200 left, as when it was replaced
    [only] = data["layers"]
    assert only["words"] == "2,800.00 SGD paid, 25,200.00 SGD to pay"
    # A second payment, then the quote is paid in full by a payment over what was left.
    second = await pay(uow, me, space, quote, "20200", "Tiles and labour")
    assert layer(second.view)["left"]["text"] == "2,000.00 SGD left"
    third = await pay(uow, me, space, quote, "5000", "Extras")
    data = layer(third.view)
    assert data["total"]["text"] == "28,000.00 SGD" and data["layers"][0]["words"] == "paid in full"
    over = await pay(uow, me, space, quote, "500", "One more")
    assert layer(over.view)["total"]["text"] == "28,500.00 SGD"  # counts what was really paid
    assert layer(over.view)["left"]["text"] == "1,500.00 SGD left"


async def test_the_page_api_carries_the_sheet_of_a_plan_with_its_payments(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    space, quote = await renovation(uow, me)
    await pay(uow, me, space, quote, "2800", "Deposit")
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        body = (await browser.get(f"/api/spaces/{space}")).json()
        sheet = body["plans"][str(quote)]
        assert sheet["paid"]["text"] == "2,800.00 SGD"
        assert sheet["toPay"]["text"] == "25,200.00 SGD"
        [line] = sheet["payments"]
        assert (line["label"], line["amount"]["text"]) == ("Deposit", "2,800.00 SGD")
        assert line["dateText"] == "Mon 28 Dec"  # when the money went out, in the user's zone
        item = next(i for i in body["items"] if i["id"] == str(quote))
        assert item["data"]["settled"] is False and item["data"]["pays"] is None
        # The Fully paid switch is an ordinary change of the plan, and Undo reopens it.
        done = await browser.send(
            "PATCH",
            f"/api/spaces/{space}/items/{quote}",
            {"op_id": op(), "changes": {"settled": True}},
        )
        assert done.status_code == 200, done.text
        shown = done.json()["space"]
        assert shown["plans"][str(quote)]["words"] == "paid in full"
        [only] = next(b for b in shown["blocks"] if b["block"] == "layers")["data"]["layers"]
        assert only["amount"]["text"] == "2,800.00 SGD"
        undone = await browser.send(
            "POST", "/api/spaces/undo", {"token": done.json()["undo"]["token"]}
        )
        reopened = undone.json()["space"]
        assert reopened["plans"][str(quote)]["toPay"]["text"] == "25,200.00 SGD"


async def test_a_payment_must_pay_a_planned_cost_of_this_space(uow: UowFactory) -> None:
    me = await person(uow, MEMBER)
    space, quote = await renovation(uow, me)
    first = await pay(uow, me, space, quote, "100", "Deposit")
    payment = first.changed[0]
    with pytest.raises(InvalidInput):
        await pay(uow, me, space, payment, "5")  # towards another payment
    with pytest.raises(InvalidInput):
        await pay(uow, me, space, uuid4(), "5")  # towards nothing
    other = await make_space(uow, me, "Other space", [DraftItem("q", QUOTE)])
    with pytest.raises(InvalidInput):
        await pay(uow, me, space, other.view.items[0].id, "5")  # another space's plan
    tx = await spend(uow, me, "9")
    swap = {"kind": "cost", "label": "Ah Seng quote", "linked": True, "transaction_id": str(tx)}
    with pytest.raises(InvalidInput):  # a plan with payments stays planned
        await space_cases.update_item(uow(), me, space, quote, swap, op_id=uuid4(), now=NOW)
    again = {**swap, "label": "Again", "pays": str(quote)}
    await space_cases.add_item(uow(), me, space, again, op_id=uuid4(), now=NOW)
    with pytest.raises(Conflict):  # a transaction counts once in a space
        await space_cases.add_item(uow(), me, space, again, op_id=uuid4(), now=NOW)


async def test_removing_a_plan_leaves_its_payments_and_undo_puts_everything_back(
    uow: UowFactory,
) -> None:
    me = await person(uow, MEMBER)
    space, quote = await renovation(uow, me)
    await pay(uow, me, space, quote, "2800", "Deposit")
    removed = await space_cases.remove_item(uow(), me, space, quote, op_id=uuid4(), now=NOW)
    assert [getattr(i.data, "label", "") for i in removed.view.items] == ["Deposit"]  # never lost
    data = layer(removed.view)
    assert [(x["label"], x["spent"], x["words"]) for x in data["layers"]] == [
        ("Deposit", True, None)
    ]
    assert data["total"]["text"] == "2,800.00 SGD" and data["left"]["text"] == "27,200.00 SGD left"
    assert removed.undo is not None
    back = await space_cases.undo(uow(), me, removed.undo.token, now=NOW)
    assert back is not None
    data = layer(back)
    assert data["total"]["text"] == "28,000.00 SGD"
    assert data["layers"][0]["words"] == "2,800.00 SGD paid, 25,200.00 SGD to pay"


async def test_settling_and_removing_a_payment_each_undo_exactly(uow: UowFactory) -> None:
    me = await person(uow, MEMBER)
    space, quote = await renovation(uow, me)
    paid = await pay(uow, me, space, quote, "2800", "Deposit")
    settle = await space_cases.update_item(
        uow(), me, space, quote, {"settled": True}, op_id=uuid4(), now=NOW
    )
    assert layer(settle.view)["total"]["text"] == "2,800.00 SGD"
    assert settle.undo is not None
    reopened = await space_cases.undo(uow(), me, settle.undo.token, now=NOW)
    assert reopened is not None and layer(reopened)["total"]["text"] == "28,000.00 SGD"
    gone = await space_cases.remove_item(uow(), me, space, paid.changed[0], op_id=uuid4(), now=NOW)
    assert layer(gone.view)["layers"][0]["words"] is None  # a plain plan again
    assert gone.undo is not None
    again = await space_cases.undo(uow(), me, gone.undo.token, now=NOW)
    assert again is not None and layer(again)["layers"][0]["paid"]["text"] == "2,800.00 SGD"
    assert paid.undo is not None
    final = await space_cases.undo(uow(), me, paid.undo.token, now=NOW)  # the payment itself
    assert final is not None and [i.data.kind for i in final.items] == ["cost"]


async def test_a_payment_whose_expense_was_deleted_is_reported_and_the_plan_keeps_counting(
    uow: UowFactory,
) -> None:
    me = await person(uow, MEMBER)
    space, quote = await renovation(uow, me)
    first = await pay(uow, me, space, quote, "2800", "Deposit")
    second = await pay(uow, me, space, quote, "1000", "Tiles")
    tx = second.view.items[-1].data.transaction_id  # type: ignore[union-attr]
    assert tx is not None
    await tx_cases.delete_transaction(uow(), me, tx)
    view = await space_cases.get_space(uow(), me, space, now=NOW)
    data = layer(view)
    assert (data["total"]["text"], data["paid"]["text"]) == ("28,000.00 SGD", "2,800.00 SGD")
    assert [u["label"] for u in data["unavailable"]] == ["Tiles"]
    assert first.changed[0] in {i.id for i in view.items}


async def test_a_layout_naming_only_the_plan_shows_its_payments_and_adds_no_second_block(
    uow: UowFactory,
) -> None:
    me = await person(uow, MEMBER)
    layout = {"blocks": [{"block": "layers", "version": 1, "items": ["q"], "heading": "Quote"}]}
    made = await make_space(
        uow, me, "Kitchen", [DraftItem("q", QUOTE)], layout, budget=Money.of("30000", "SGD")
    )
    added = await pay(uow, me, sid(made), made.view.items[0].id, "2800", "Deposit")
    assert [b["block"] for b in added.view.blocks] == ["layers"]  # no block added for it
    assert str(added.changed[0]) in added.view.blocks[0]["itemIds"]
    assert layer(added.view)["paid"]["text"] == "2,800.00 SGD"
