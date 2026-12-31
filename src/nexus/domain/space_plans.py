"""A planned cost and what was paid towards it, finished, for its sheet (ADR 0009).

The page's sheet for a planned cost lists its payments and says what is paid and what is to
pay. Those figures and words are decided here, from the same lines the layers block adds up
(``domain/space_costs.py``), so the sheet and the block never disagree. Pure, no I/O.
"""

from collections.abc import Sequence
from uuid import UUID

from nexus.domain.money import Money
from nexus.domain.space_block_shapes import PlanPay
from nexus.domain.space_blocks import RenderContext, day_text, money_figure
from nexus.domain.space_costs import ledger_amount, payments_by_plan, plan_line
from nexus.domain.spaces import Item


def plan_pays(items: Sequence[Item], ctx: RenderContext) -> dict[str, PlanPay]:
    """For each planned cost that has payments, by its item id: what it counts for, what is
    paid and to pay, and the payments (oldest first) with the ones that could not be counted. A
    plan with no payments has no entry."""
    found: dict[str, PlanPay] = {}
    by_id: dict[UUID, Item] = {i.id: i for i in items}
    for plan_id, paying in payments_by_plan(items).items():
        plan = by_id[plan_id]
        planned = ledger_amount(plan, {}) or Money.zero(ctx.home_currency)
        line, unavailable = plan_line(plan, paying, ctx.ledger, ctx.paid_on)
        zero = Money.zero(planned.currency)
        found[str(plan_id)] = {
            "planned": money_figure(planned),
            "counts": money_figure(line.counts if line else zero),
            "paid": money_figure(line.paid if line else zero),
            "toPay": money_figure(line.to_pay if line else zero),
            "words": line.words if line else None,
            "payments": [
                {
                    "itemId": p.item_id,
                    "label": p.label,
                    "dateText": day_text(p.day, ctx.today) if p.day else None,
                    "amount": money_figure(p.amount),
                }
                for p in (line.payments if line else ())
            ],
            "unavailable": unavailable,
        }
    return found
