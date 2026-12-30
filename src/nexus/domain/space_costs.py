"""What each cost counts for in a space (ADR 0009). Pure functions, no I/O.

A planned cost has an amount. A payment is a cost linked to one of the user's ledger transactions
whose ``pays`` names the plan it is towards; a plan can have many. The plan keeps its amount: it
counts for that until more than that was paid, then for what was paid, and once ``settled`` for
what was paid whatever was planned. A payment counts inside its plan and never beside it, so
nothing is counted twice, and its money is "paid" while the rest of the plan is "to pay".

A payment whose transaction is gone, or is in another currency than the plan, is left out and
reported, and the plan keeps counting. A payment whose plan is gone (or not in view) is an
ordinary spent cost. A plan with no payments, and a linked cost that pays nothing, count as they
always did: the planned amount, the ledger's amount.

``domain/space_blocks.py`` words these lines for the page; ``domain/space_plans.py`` words one
plan for its sheet.
"""

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from nexus.domain.money import Money
from nexus.domain.space_block_shapes import Unavailable
from nexus.domain.spaces import CostData, Item

REMOVED_REASON = "removed from your ledger"
NOTHING_PAID_REASON = "settled with nothing paid"
PAID_IN_FULL = "paid in full"


@dataclass(frozen=True, slots=True)
class Payment:
    item_id: str
    label: str
    amount: Money
    day: date | None  # when the transaction happened, in the user's own zone


@dataclass(frozen=True, slots=True)
class CostLine:
    """One thing the money counts for: what it counts for, and how much of that is paid. For a
    plan with payments, ``payments`` lists them, oldest first."""

    ids: list[str]
    label: str
    counts: Money
    paid: Money
    spent: bool  # nothing is left to pay of it
    payments: tuple[Payment, ...] = ()

    @property
    def to_pay(self) -> Money:
        return self.counts - self.paid

    @property
    def words(self) -> str | None:
        """ "2,800.00 SGD paid, 25,200.00 SGD to pay" or "paid in full"; None for a cost that
        has no payments (the page says Planned or Spent)."""
        if not self.payments:
            return None
        return PAID_IN_FULL if self.to_pay.is_zero else f"{self.paid} paid, {self.to_pay} to pay"


def ledger_amount(item: Item, ledger: Mapping[UUID, Money]) -> Money | None:
    """A cost's amount: the ledger's for a linked one (None when its transaction is gone), the
    planned one otherwise. None for anything that is not a cost."""
    data = item.data
    if not isinstance(data, CostData):
        return None
    if data.linked:
        return ledger.get(data.transaction_id) if data.transaction_id else None
    return Money.of(data.amount, data.currency) if data.amount and data.currency else None


def left_out_reason(amount: Money | None, currency: str) -> str | None:
    """Why a cost cannot be added into ``currency``, in finished words; None when it can."""
    if amount is None:
        return REMOVED_REASON
    return None if amount.currency == currency else f"in {amount.currency}, not {currency}"


def payments_by_plan(items: Sequence[Item]) -> dict[UUID, list[Item]]:
    """The payments of each planned cost among ``items``, in the order given. A payment whose
    plan is not a planned cost here is under no plan."""
    plans = {i.id for i in items if isinstance(i.data, CostData) and not i.data.linked}
    found: dict[UUID, list[Item]] = defaultdict(list)
    for i in items:
        if isinstance(i.data, CostData) and i.data.pays in plans:
            found[i.data.pays].append(i)
    return found


def plan_line(
    plan: Item,
    paying: Sequence[Item],
    ledger: Mapping[UUID, Money],
    days: Mapping[UUID, date],
) -> tuple[CostLine | None, list[Unavailable]]:
    """What a planned cost counts for, given its payments, and the payments that cannot be
    counted. The line is None when the plan counts for nothing (settled, nothing paid), which is
    reported against the plan itself."""
    data, planned = plan.data, ledger_amount(plan, {})
    if not isinstance(data, CostData) or planned is None:
        raise ValueError("a plan is a planned cost")
    counted: list[Payment] = []
    left_out: list[Unavailable] = []
    for item in paying:
        pay = item.data
        if not isinstance(pay, CostData):
            continue
        amount = ledger_amount(item, ledger)
        why = left_out_reason(amount, planned.currency)
        if amount is None or why is not None:
            left_out.append(
                {"itemId": str(item.id), "label": pay.label, "reason": why or REMOVED_REASON}
            )
            continue
        day = days.get(pay.transaction_id) if pay.transaction_id else None
        counted.append(Payment(str(item.id), pay.label, amount, day))
    counted.sort(key=lambda p: p.day or date.max)  # stable: one day keeps the order added in
    paid = sum((p.amount for p in counted), Money.zero(planned.currency))
    counts = paid if data.settled else (planned if planned >= paid else paid)
    if counts.is_zero:
        nothing: Unavailable = {
            "itemId": str(plan.id),
            "label": data.label,
            "reason": NOTHING_PAID_REASON,
        }
        return None, [nothing, *left_out]
    line = CostLine(
        [str(plan.id)], data.label, counts, paid, bool(counted) and counts == paid, tuple(counted)
    )
    return line, left_out


def count_costs(
    shown: Sequence[Item],
    ledger: Mapping[UUID, Money],
    days: Mapping[UUID, date],
    budget_currency: str | None,
    home_currency: str,
) -> tuple[str, list[CostLine], list[Unavailable]]:
    """The costs among ``shown`` as lines to add up: the currency they are added in (the
    budget's, else the first cost's, else the user's home currency), the lines in the order the
    costs were added, and what had to be left out, in the same order."""
    costs = [(n, i) for n, i in enumerate(shown) if isinstance(i.data, CostData)]
    amounts = {i.id: ledger_amount(i, ledger) for _, i in costs}
    first = next((a for a in amounts.values() if a is not None), None)
    currency = budget_currency or (first.currency if first else home_currency)
    counted = {
        i.id
        for _, i in costs
        if (a := amounts[i.id]) is not None and not _linked(i) and a.currency == currency
    }
    paying = payments_by_plan([i for _, i in costs if i.id in counted or _pays(i) in counted])
    lines: list[CostLine] = []
    left_out: list[tuple[int, Unavailable]] = []
    for n, item in costs:
        data = item.data
        if not isinstance(data, CostData) or _pays(item) in counted:
            continue  # a payment is counted inside its plan
        if item.id in counted:
            line, why = plan_line(item, paying[item.id], ledger, days)
            left_out += [(n, u) for u in why]
            lines += [line] if line else []
            continue
        amount = amounts[item.id]
        reason = left_out_reason(amount, currency)
        if amount is None or reason is not None:
            left_out.append(
                (
                    n,
                    {
                        "itemId": str(item.id),
                        "label": data.label,
                        "reason": reason or REMOVED_REASON,
                    },
                )
            )
            continue
        paid = amount if data.linked else Money.zero(currency)
        lines.append(CostLine([str(item.id)], data.label, amount, paid, data.linked))
    return currency, lines, [u for _, u in sorted(left_out, key=lambda pair: pair[0])]


def cost_detail(
    item: Item,
    by_id: Mapping[UUID, Item],
    ledger: Mapping[UUID, Money],
    days: Mapping[UUID, date],
    paying: Mapping[UUID, Sequence[Item]],
) -> tuple[str | None, Money | None]:
    """The words under a cost in a list and the amount beside it, as the cost counts. The words
    are None when its transaction is gone (the caller says so); the amount is None when it
    counts for nothing."""
    data = item.data
    if not isinstance(data, CostData):
        raise ValueError("a cost")
    if not data.linked:
        line, _ = plan_line(item, paying.get(item.id, ()), ledger, days)
        return (line.words or "Planned", line.counts) if line else ("Nothing paid", None)
    amount = ledger_amount(item, ledger)
    if amount is None:
        return None, None
    plan = by_id.get(data.pays) if data.pays else None
    if plan is not None and isinstance(plan.data, CostData) and not plan.data.linked:
        return f"Payment on {plan.data.label}", amount
    return "Spent", amount


def _linked(item: Item) -> bool:
    return isinstance(item.data, CostData) and item.data.linked


def _pays(item: Item) -> UUID | None:
    return item.data.pays if isinstance(item.data, CostData) else None


def other_line(rest: Sequence[CostLine], currency: str) -> CostLine:
    """Several lines grouped as one "Other", counting for what they count for together."""
    zero = Money.zero(currency)
    return CostLine(
        [i for line in rest for i in line.ids],
        "Other",
        sum((line.counts for line in rest), zero),
        sum((line.paid for line in rest), zero),
        all(line.spent for line in rest),
        tuple(p for line in rest for p in line.payments),
    )
