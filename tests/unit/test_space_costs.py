"""A planned cost and its payments (ADR 0009): what each counts for, never twice.

The two cases that started it: "paid ah seng 10% deposit" on a 28,000 quote leaves 25,200 to pay
and the plan standing, and "62.40 of groceries" leaves a running plan standing.
"""

from datetime import date
from typing import Any
from uuid import UUID

import pytest

from nexus.domain.errors import InvalidInput
from nexus.domain.money import Money
from nexus.domain.space_blocks import RenderContext, render_space
from nexus.domain.space_plans import plan_pays
from nexus.domain.spaces import ItemId, edit_item, new_item, parse_item
from tests.unit.test_space_blocks import NOW, TODAY, Scene, agree, ctx, fig, shape, ts_shape

SGD = "SGD"


class Plans(Scene):
    """A space with a budget, a planned cost and payments that read from a fake ledger."""

    def __init__(self, budget: str | None = "30000", **kw: Any) -> None:
        super().__init__(budget=Money.of(budget, SGD) if budget else None, **kw)
        self.ledger: dict[UUID, Money] = {}
        self.days: dict[UUID, date] = {}
        self._tx = 900

    def plan(self, label: str, amount: str, **extra: Any) -> Any:
        return self.add(
            {"kind": "cost", "label": label, "amount": amount, "currency": SGD, **extra}
        )

    def pay(self, plan: Any, label: str, amount: str, day: str | None = None, **extra: Any) -> Any:
        tx = UUID(int=self._tx)
        self._tx += 1
        self.ledger[tx] = Money.of(amount, extra.pop("currency", SGD))
        if day:
            self.days[tx] = date.fromisoformat(day)
        pays = {"pays": str(plan.id)} if plan is not None else {}
        return self.add(
            {"kind": "cost", "label": label, "linked": True, "transaction_id": str(tx), **pays}
        )

    def context(self) -> RenderContext:
        return RenderContext(
            today=TODAY, zone=ctx().zone, home_currency=SGD, ledger=self.ledger, paid_on=self.days
        )

    def layers(self, *named: Any) -> dict[str, Any]:
        return self.data("layers", *named, c=self.context())

    def sheet(self) -> dict[str, Any]:
        return dict(plan_pays(self.items, self.context()))


def counts(data: dict[str, Any]) -> tuple[float, float, float, float | None]:
    left = data["left"]["value"] if data["left"] else None
    return data["total"]["value"], data["paid"]["value"], data["toPay"]["value"], left


# --- the deposit, and a running category ------------------------------------------------------


def test_a_deposit_leaves_the_quote_standing_and_counts_what_is_left_to_pay() -> None:
    s = Plans()
    quote = s.plan("Ah Seng quote", "28000")
    s.pay(quote, "Deposit", "2800", "2026-12-28")
    data = s.layers()
    assert counts(data) == (28000.0, 2800.0, 25200.0, 2000.0)  # budget 30,000 less 28,000
    [layer] = data["layers"]
    assert layer["itemIds"] == [str(quote.id)]
    assert layer["amount"] == fig("28,000.00 SGD", 28000.0)
    assert layer["words"] == "2,800.00 SGD paid, 25,200.00 SGD to pay"
    assert layer["paidShare"] == 0.1 and layer["spent"] is False


def test_a_purchase_within_a_running_category_leaves_the_plan_standing() -> None:
    s = Plans(budget="2400")
    food = s.plan("Groceries", "500")
    s.pay(food, "Supermarket", "62.40")
    data = s.layers()
    assert counts(data) == (500.0, 62.4, 437.6, 1900.0)
    assert data["layers"][0]["words"] == "62.40 SGD paid, 437.60 SGD to pay"


# --- the sums ---------------------------------------------------------------------------------


def test_several_payments_add_up_inside_one_layer_and_the_plan_keeps_its_amount() -> None:
    s = Plans()
    quote = s.plan("Ah Seng quote", "28000")
    s.pay(quote, "Deposit", "2800", "2026-12-20")
    s.pay(quote, "Tiles", "5000", "2026-12-22")
    data = s.layers()
    assert len(data["layers"]) == 1
    assert counts(data) == (28000.0, 7800.0, 20200.0, 2000.0)


def test_paying_more_than_planned_counts_what_was_really_paid() -> None:
    s = Plans(budget="1000")
    florist = s.plan("Florist", "300")
    s.pay(florist, "Florist", "350")
    data = s.layers()
    assert counts(data) == (350.0, 350.0, 0.0, 650.0)
    layer = data["layers"][0]
    assert layer["amount"] == fig("350.00 SGD", 350.0)
    assert layer["words"] == "paid in full" and layer["spent"] is True and layer["paidShare"] == 1.0


def test_a_plan_paid_exactly_is_paid_in_full() -> None:
    s = Plans(budget="1000")
    s.pay(s.plan("Florist", "300"), "Florist", "300")
    layer = s.layers()["layers"][0]
    assert layer["words"] == "paid in full" and layer["spent"] is True


def test_a_settled_plan_counts_what_was_paid_not_the_plan() -> None:
    s = Plans(budget="1000")
    florist = s.plan("Florist", "300", settled=True)
    s.pay(florist, "Florist", "280")
    data = s.layers()
    assert counts(data) == (280.0, 280.0, 0.0, 720.0)
    assert data["layers"][0]["words"] == "paid in full"


def test_reopening_a_settled_plan_counts_the_plan_again() -> None:
    s = Plans(budget="1000")
    florist = s.plan("Florist", "300")
    s.pay(florist, "Florist", "280")
    assert counts(s.layers()) == (300.0, 280.0, 20.0, 700.0)


def test_a_settled_plan_with_nothing_paid_counts_for_nothing_and_says_so() -> None:
    s = Plans(budget="1000")
    s.plan("Florist", "300", settled=True)
    data = s.layers()
    assert data["layers"] == [] and data["total"] == fig("Nothing yet", 0.0)
    assert data["unavailable"] == [
        {"itemId": str(UUID(int=1)), "label": "Florist", "reason": "settled with nothing paid"}
    ]


def test_a_plan_with_no_payments_and_a_plain_linked_cost_count_as_they_always_did() -> None:
    s = Plans(budget="1000")
    s.plan("Cake", "100")
    s.pay(None, "Hall", "250")
    data = s.layers()
    assert counts(data) == (350.0, 250.0, 100.0, 650.0)
    cake, hall = sorted(data["layers"], key=lambda x: x["label"])
    assert (cake["words"], cake["spent"], cake["paidShare"]) == (None, False, 0.0)
    assert (hall["words"], hall["spent"], hall["paidShare"]) == (None, True, 1.0)


def test_payments_follow_their_plan_when_a_layout_names_only_the_plan() -> None:
    s = Plans(budget="1000")
    cake = s.plan("Cake", "100")
    other = s.plan("Hall", "400")
    pay = s.pay(cake, "Deposit", "30")
    data = s.layers(cake)
    assert [x["label"] for x in data["layers"]] == ["Cake"]
    assert data["layers"][0]["paid"] == fig("30.00 SGD", 30.0)
    out = s.render("layers", cake)
    assert out["itemIds"] == [str(cake.id), str(pay.id)]
    assert str(other.id) not in out["itemIds"]


def test_a_payment_is_counted_once_even_when_the_layout_names_it_beside_its_plan() -> None:
    s = Plans(budget="1000")
    cake = s.plan("Cake", "100")
    pay = s.pay(cake, "Deposit", "30")
    data = s.layers(cake, pay)
    assert len(data["layers"]) == 1 and counts(data) == (100.0, 30.0, 70.0, 900.0)


def test_a_payment_alone_without_its_plan_on_the_page_stands_as_a_spent_cost() -> None:
    s = Plans(budget="1000")
    cake = s.plan("Cake", "100")
    pay = s.pay(cake, "Deposit", "30")
    data = s.layers(pay)
    assert [(x["label"], x["spent"]) for x in data["layers"]] == [("Deposit", True)]


# --- when the plan or the money goes ----------------------------------------------------------


def test_a_removed_plan_leaves_its_payments_as_ordinary_spent_costs() -> None:
    s = Plans(budget="30000")
    quote = s.plan("Ah Seng quote", "28000")
    s.pay(quote, "Deposit", "2800")
    s.items = [i for i in s.items if i.id != quote.id]  # the plan is deleted; pays now dangles
    data = s.layers()
    assert [(x["label"], x["spent"], x["words"]) for x in data["layers"]] == [
        ("Deposit", True, None)
    ]
    assert counts(data) == (2800.0, 2800.0, 0.0, 27200.0)


def test_a_payment_whose_transaction_was_deleted_is_reported_and_the_plan_keeps_counting() -> None:
    s = Plans(budget="1000")
    cake = s.plan("Cake", "100")
    gone = s.pay(cake, "Deposit", "30")
    s.pay(cake, "Second", "20")
    del s.ledger[gone.data.transaction_id]  # the expense was deleted from the ledger
    data = s.layers()
    assert counts(data) == (100.0, 20.0, 80.0, 900.0)
    assert data["unavailable"] == [
        {"itemId": str(gone.id), "label": "Deposit", "reason": "removed from your ledger"}
    ]


def test_a_payment_in_another_currency_stays_out_of_the_sums_and_is_reported() -> None:
    s = Plans(budget="1000")
    cake = s.plan("Cake", "100")
    s.pay(cake, "Euro deposit", "30", currency="EUR")
    data = s.layers()
    assert counts(data) == (100.0, 0.0, 100.0, 900.0)
    assert data["layers"][0]["words"] is None  # nothing counted: it reads as a plain plan
    assert data["unavailable"][0]["reason"] == "in EUR, not SGD"


def test_other_groups_plans_with_their_paid_part_and_the_ten_layer_cap_holds() -> None:
    s = Plans(budget=None)
    plans = [s.plan(f"P{n}", str(1000 - n)) for n in range(11)]
    s.pay(plans[10], "Deposit", "100")  # the smallest plan falls into Other
    data = s.layers()
    assert len(data["layers"]) == 10
    other = data["layers"][-1]
    assert other["label"] == "Other" and len(other["itemIds"]) == 2
    assert other["paid"] == fig("100.00 SGD", 100.0)
    assert other["words"] is not None and "paid" in other["words"]
    assert other["spent"] is False


def test_two_currencies_left_over_only_when_the_plan_is_in_the_other_one() -> None:
    s = Plans(budget="1000")
    s.plan("Cake", "100")
    s.add({"kind": "cost", "label": "Hall", "amount": "50", "currency": SGD})
    assert s.layers()["unavailable"] == []


# --- the list block, the sheet and the page's other readers ----------------------------------


def test_the_list_row_of_a_plan_says_what_is_paid_and_a_payment_says_what_it_is_on() -> None:
    s = Plans()
    quote = s.plan("Ah Seng quote", "28000")
    s.pay(quote, "Deposit", "2800")
    rows = s.data("list", c=s.context())["rows"]
    plan_row, pay_row = rows
    assert plan_row["detail"] == "2,800.00 SGD paid, 25,200.00 SGD to pay"
    assert plan_row["figure"] == fig("28,000.00 SGD", 28000.0)
    assert pay_row["detail"] == "Payment on Ah Seng quote"
    assert pay_row["figure"] == fig("2,800.00 SGD", 2800.0)


def test_the_sheet_lists_payments_oldest_first_with_their_day() -> None:
    s = Plans()
    quote = s.plan("Ah Seng quote", "28000")
    s.pay(quote, "Tiles", "5000", "2026-12-22")
    s.pay(quote, "Deposit", "2800", "2026-12-20")
    s.plan("Cake", "100")
    sheet = s.sheet()
    assert list(sheet) == [str(quote.id)]  # only a plan with payments
    pay = sheet[str(quote.id)]
    assert [(p["label"], p["dateText"]) for p in pay["payments"]] == [
        ("Deposit", "Sun 20 Dec"),
        ("Tiles", "Tue 22 Dec"),
    ]
    assert pay["paid"] == fig("7,800.00 SGD", 7800.0)
    assert pay["toPay"] == fig("20,200.00 SGD", 20200.0)
    assert pay["planned"] == fig("28,000.00 SGD", 28000.0)


# --- the rules --------------------------------------------------------------------------------


def test_old_costs_load_unchanged_and_the_new_fields_default_off() -> None:
    old = parse_item({"kind": "cost", "label": "Cake", "amount": "45", "currency": "SGD"})
    assert old.pays is None and old.settled is False  # type: ignore[union-attr]
    linked = parse_item({"kind": "cost", "label": "Hall", "linked": True})
    assert linked.pays is None  # type: ignore[union-attr]


def test_a_payment_must_pay_towards_a_planned_cost_of_the_space() -> None:
    s = Plans()
    quote = s.plan("Quote", "100")
    pay = s.pay(quote, "Deposit", "10")
    tx = {"linked": True, "transaction_id": str(UUID(int=950))}

    def make(pays: UUID | None) -> None:
        s.add({"kind": "cost", "label": "X", **tx, "pays": str(pays)})

    with pytest.raises(InvalidInput):
        make(pay.id)  # towards another payment
    with pytest.raises(InvalidInput):
        make(UUID(int=777))  # towards nothing
    with pytest.raises(InvalidInput):
        parse_item(
            {"kind": "cost", "label": "X", "amount": "5", "currency": SGD, "pays": str(quote.id)}
        )
    with pytest.raises(InvalidInput):
        parse_item(
            {"kind": "cost", "label": "X", "amount": "5", "currency": SGD, "settled": True} | tx
        )


def test_a_plan_with_payments_cannot_be_turned_into_a_linked_cost() -> None:
    s = Plans()
    quote = s.plan("Quote", "100")
    s.pay(quote, "Deposit", "10")
    swap = parse_item(
        {"kind": "cost", "label": "Quote", "linked": True, "transaction_id": str(UUID(int=951))}
    )
    with pytest.raises(InvalidInput):
        edit_item(s.space, s.items, quote.id, swap, NOW)


def test_an_orphan_payment_can_still_be_edited_and_put_back() -> None:
    s = Plans()
    quote = s.plan("Quote", "100")
    pay = s.pay(quote, "Deposit", "10")
    kept = [i for i in s.items if i.id != quote.id]  # the plan was removed
    renamed = parse_item({**pay.data.model_dump(mode="json"), "label": "Deposit paid"})
    assert edit_item(s.space, kept, pay.id, renamed, NOW).data.label == "Deposit paid"  # type: ignore[union-attr]
    # Undo of its removal, with the plan gone:
    again = new_item(s.space, [], pay.data, NOW, id=ItemId(pay.id), restoring=True)
    assert again.data == pay.data


def test_settling_and_reopening_are_plain_edits_that_restore_exactly() -> None:
    s = Plans()
    quote = s.plan("Quote", "100")
    before = quote.data.model_dump(mode="json")
    settled = edit_item(s.space, s.items, quote.id, parse_item({**before, "settled": True}), NOW)
    assert settled.data.settled is True  # type: ignore[union-attr]
    back = edit_item(s.space, s.items, quote.id, parse_item(before), NOW)
    assert back.data.model_dump(mode="json") == before


def test_every_block_still_renders_with_payments_in_the_space() -> None:
    s = Plans()
    s.pay(s.plan("Quote", "100"), "Deposit", "10")
    out = render_space(s.space, s.items, ctx())
    assert {b["block"] for b in out} <= {"list", "notes"}


def test_a_plans_sheet_is_handed_exactly_the_fields_types_ts_declares() -> None:
    s = Plans()
    quote = s.plan("Ah Seng quote", "28000")
    s.pay(quote, "Deposit", "2800", "2026-12-20")
    s.pay(quote, "Euro", "5", currency="EUR")  # left out: it fills `unavailable`
    agree(ts_shape("PlanPay"), shape(s.sheet()[str(quote.id)]), "PlanPay")
