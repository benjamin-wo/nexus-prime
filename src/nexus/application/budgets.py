"""Monthly budgets: set, remove, progress this month, and alerts at 50/80/100%.

Budgets are in the user's home currency and measured against this month's
confirmed spending, with foreign amounts converted at their day's rate (the
same figures as the dashboard). A budget has a usual limit, the same every month, and a
month can have a limit of its own instead (an override, for that month only); nothing
rolls over.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from nexus.application import categories as category_cases
from nexus.application import transactions as tx_cases
from nexus.application.categories import require_category
from nexus.application.fx import RateSource
from nexus.application.ports import UnitOfWork
from nexus.domain.errors import InvalidInput, NotFound
from nexus.domain.ledger import User, UserId
from nexus.domain.money import Money
from nexus.domain.notifications import Kind, Level
from nexus.domain.phrases import Phrase, phrase
from nexus.domain.planning import (
    Budget,
    BudgetOverride,
    limit_for,
    month_start,
    next_month_start,
    reached,
)
from nexus.domain.voice import DEFAULT, VoiceSettings

type UowFactory = Callable[[], UnitOfWork]

TELEGRAM_SEND = "telegram.send"
MONTHS_AHEAD = 12  # how far ahead a month's limit can be set (and the Budgets page can look)


@dataclass(frozen=True, slots=True)
class BudgetStatus:
    budget: Budget
    name: str  # "Overall" or the category's name
    spent: Money  # this month (or the month asked for), in the home currency
    unconverted: list[Money]  # foreign spending left out for want of a rate (overall only)
    limit: Money  # the limit of the month measured: its override, else the usual limit
    overridden: bool = False  # the month has a limit of its own

    @property
    def percent(self) -> int:
        """Whole percent used, rounded down (so 99.9% shows as 99)."""
        return int(self.spent.amount * 100 // self.limit.amount)

    @property
    def remaining(self) -> Money:
        return self.limit - self.spent


def _month(user: User, now: datetime, month: date | None = None) -> tuple[date, datetime, datetime]:
    """The month (this one unless ``month`` names another) as its first day and the
    instants it begins and ends, in the user's timezone."""
    tz = ZoneInfo(user.timezone)
    first = month_start(month or now.astimezone(tz).date())
    return (
        first,
        datetime.combine(first, time(), tzinfo=tz),
        datetime.combine(next_month_start(first), time(), tzinfo=tz),
    )


def _months_after(first: date, count: int) -> date:
    index = first.year * 12 + first.month - 1 + count
    return date(index // 12, index % 12 + 1, 1)


async def set_budget(
    uow: UnitOfWork, user: User, category_id: UUID | None, limit: Money, *, now: datetime
) -> Budget:
    """Create or change the monthly limit, overall (no category) or for one category."""
    if limit.currency != user.home_currency:
        raise InvalidInput(f"budgets are in your home currency ({user.home_currency})")
    if not limit.is_positive:
        raise InvalidInput("a budget must be more than zero")
    async with uow:
        if category_id is not None:
            await require_category(uow.ledger, user.id, category_id)
        stored = await uow.planning.upsert_budget(
            Budget(uuid4(), user.id, category_id, limit, now, now)
        )
        await uow.commit()
    return stored


async def set_override(
    uow: UnitOfWork, user: User, budget_id: UUID, month: date, limit: Money, *, now: datetime
) -> BudgetOverride:
    """Give one month of a budget a limit of its own, instead of the usual limit. Checked
    like a usual limit: in the home currency and more than zero. Only this month or one of
    the next ``MONTHS_AHEAD``: past months keep the limit they were measured against."""
    if limit.currency != user.home_currency:
        raise InvalidInput(f"budgets are in your home currency ({user.home_currency})")
    if not limit.is_positive:
        raise InvalidInput("a budget must be more than zero")
    first = month_start(month)
    this = _month(user, now)[0]
    if first < this:
        raise InvalidInput("a past month keeps the limit it had")
    if first > _months_after(this, MONTHS_AHEAD):
        raise InvalidInput(f"a limit can be set at most {MONTHS_AHEAD} months ahead")
    async with uow:
        if await uow.planning.get_budget(user.id, budget_id) is None:
            raise NotFound("budget not found")
        stored = await uow.planning.upsert_override(
            BudgetOverride(budget_id, user.id, first, limit, now, now)
        )
        await uow.commit()
    return stored


async def clear_override(
    uow: UnitOfWork, user: User, budget_id: UUID, month: date, *, now: datetime
) -> None:
    """Take a month back to the budget's usual limit (nothing to do if it has none). Like
    setting one, only this month or a coming one: a past month keeps the limit it had."""
    if month_start(month) < _month(user, now)[0]:
        raise InvalidInput("a past month keeps the limit it had")
    async with uow:
        if await uow.planning.get_budget(user.id, budget_id) is None:
            raise NotFound("budget not found")
        await uow.planning.delete_override(user.id, budget_id, month_start(month))
        await uow.commit()


async def remove_budget(uow: UnitOfWork, actor: UserId, budget_id: UUID) -> None:
    async with uow:
        if not await uow.planning.delete_budget(actor, budget_id):
            raise NotFound("budget not found")
        await uow.commit()


async def budget_statuses(
    uow: UowFactory, rates: RateSource, user: User, *, now: datetime, month: date | None = None
) -> list[BudgetStatus]:
    """Each budget with what has been spent against it this month, or in ``month``
    (any day of it) when given, each against that month's limit: its override if it has
    one, else the usual limit (which past months are measured against too)."""
    first, start, end = _month(user, now, month)
    async with uow() as tx:
        budgets = await tx.planning.list_budgets(user.id)
        overrides = await tx.planning.overrides_for(user.id, first)
    if not budgets:
        return []
    names = {c.id: c.name for c in await category_cases.list_categories(uow(), user.id)}
    summary = await tx_cases.summarize_in_home(uow(), rates, user, start, end)
    out = summary.out
    by_category = {c.category_id: c.total for c in summary.spending_by_category}
    has_override = {o.budget_id for o in overrides}
    statuses = []
    for b in budgets:
        if b.limit.currency != summary.currency:
            continue  # set before the home currency changed; not comparable
        limit = limit_for(b, first, overrides)
        overridden = b.id in has_override
        if limit.currency != summary.currency:
            continue
        if b.is_overall:
            statuses.append(
                BudgetStatus(b, "Overall", out.total, out.unconverted, limit, overridden)
            )
        else:
            spent = by_category.get(b.category_id, Money.zero(summary.currency))
            name = names.get(b.category_id, "Category") if b.category_id else "Category"
            statuses.append(BudgetStatus(b, name, spent, [], limit, overridden))
    return statuses


def alert_text(
    status: BudgetStatus, threshold: int, month: date, voice: VoiceSettings = DEFAULT
) -> str:
    """The alert for a threshold reached. Worded for ``voice``, but never with a joke: a
    budget reached is not good news, so ``cheeky`` gets the default wording."""
    what = "overall budget" if status.budget.is_overall else f"{status.name} budget"
    when = month.strftime("%B")
    used = f"{status.spent} of {status.limit}"
    if threshold >= 100:
        return phrase(
            Phrase.BUDGET_REACHED, voice, what=what, month=when, used=used, percent=status.percent
        )
    return phrase(Phrase.BUDGET_USED, voice, threshold=threshold, what=what, month=when, used=used)


async def check_budgets(uow: UowFactory, rates: RateSource, user: User, *, now: datetime) -> int:
    """Record newly reached thresholds and queue one message per budget for the
    highest. Idempotent: a threshold is alerted once per budget per month.
    Returns how many messages were queued."""
    statuses = await budget_statuses(uow, rates, user, now=now)
    month, _, _ = _month(user, now)
    queued = 0
    async with uow() as tx:
        voice = await tx.memory.get_voice(user.id)
        for status in statuses:
            budget = status.budget
            new = await tx.planning.record_alerts(
                user.id, budget.id, month, reached(status.spent, status.limit), now
            )
            if not new:
                continue
            top = max(new)
            queued += await tx.jobs.enqueue(
                TELEGRAM_SEND,
                {
                    "user_id": str(user.id),
                    "text": alert_text(status, top, month, voice),
                    "kind": Kind.BUDGET_ALERT,
                    # Reaching the limit needs a decision; 50% and 80% are good to know.
                    "level": Level.NOW if top >= 100 else Level.DIGEST,
                    "link": "/accounting/budgets",
                },
                dedupe_key=f"budget-alert:{budget.id}:{month.isoformat()}:{top}",
                run_at=now,
            )
        await tx.commit()
    return queued
