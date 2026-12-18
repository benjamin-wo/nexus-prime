"""Budgets, bills and notification timing. Pure rules, no I/O."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from uuid import UUID

from nexus.domain.ledger import UserId
from nexus.domain.money import Money

# Alert when monthly spending reaches these percentages of a budget.
THRESHOLDS = (50, 80, 100)


@dataclass(frozen=True, slots=True)
class Budget:
    """A monthly spending limit, overall (no category) or for one category.

    ``limit`` is the usual limit, which applies to every month unless the user gave one
    month its own (a ``BudgetOverride``); nothing rolls over.
    """

    id: UUID
    user_id: UserId
    category_id: UUID | None
    limit: Money
    created_at: datetime
    updated_at: datetime

    @property
    def is_overall(self) -> bool:
        return self.category_id is None


@dataclass(frozen=True, slots=True)
class BudgetOverride:
    """A budget's limit for one month only, instead of the usual limit."""

    budget_id: UUID
    user_id: UserId
    month: date  # the first day of the month
    limit: Money
    created_at: datetime
    updated_at: datetime


def limit_for(budget: Budget, month: date, overrides: Iterable[BudgetOverride]) -> Money:
    """The limit of ``budget`` for the month containing ``month``: that month's override
    if it has one, else the usual limit."""
    first = month_start(month)
    for o in overrides:
        if o.budget_id == budget.id and o.month == first:
            return o.limit
    return budget.limit


def reached(spent: Money, limit: Money) -> list[int]:
    """Thresholds reached, exactly: 50% of 100.00 is reached at 50.00, not 49.99."""
    if spent.currency != limit.currency:
        raise ValueError("spent and limit must be in the same currency")
    return [t for t in THRESHOLDS if spent.amount * 100 >= limit.amount * t]


def month_start(day: date) -> date:
    return day.replace(day=1)


def next_month_start(day: date) -> date:
    first = month_start(day)
    return (first + timedelta(days=32)).replace(day=1)


def quiet_until(local: datetime, start: time, end: time) -> datetime | None:
    """When a notification due at ``local`` may be sent, or None if it may go now.

    Quiet hours run from ``start`` to ``end`` (local time) and may cross midnight
    (23:00 to 08:00); equal times mean there are none. ``local`` must be
    timezone-aware, in the user's timezone.
    """
    if local.tzinfo is None:
        raise ValueError("local time must be timezone-aware")
    if start == end:
        return None
    now = local.timetz().replace(tzinfo=None)
    if start < end:  # within one day: 01:00 to 06:00
        if not start <= now < end:
            return None
        return datetime.combine(local.date(), end, tzinfo=local.tzinfo)
    if end <= now < start:  # crossing midnight: the daytime is the free part
        return None
    day = local.date() if now < end else local.date() + timedelta(days=1)
    return datetime.combine(day, end, tzinfo=local.tzinfo)


# --- bills --------------------------------------------------------------------------

# Remind this many days before a bill is due.
REMINDER_OFFSETS = (7, 3, 1)
# An unpaid bill stays "overdue" this long before it rolls on to the next due date.
OVERDUE_GRACE = timedelta(days=7)


class Cadence(StrEnum):
    ONCE = "once"
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    YEARLY = "yearly"


@dataclass(frozen=True, slots=True)
class Bill:
    """A scheduled payment to remember, named by the user: rent, a regular investment,
    a transfer to savings. Never paid by the app. Marking one that counts as spending
    paid logs what was paid as an expense (unless it's already in the ledger); one
    that doesn't (money moved, not spent) is only marked done. One that points at a
    wallet is a scheduled move to it: marking it done logs the move too."""

    id: UUID
    user_id: UserId
    name: str
    amount: Money | None  # optional: many bills vary
    cadence: Cadence
    anchor: date  # the first due date; later ones follow the cadence from here
    created_at: datetime
    archived_at: datetime | None = None
    spending: bool = True  # False for money moved rather than spent: investing, saving
    # Where the money goes, for a scheduled move (never for spending): a wallet of the user's.
    wallet_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class BillOccurrence:
    """One due date of a bill, stored once something happens to it (a reminder,
    a snooze, a payment or a skip)."""

    id: UUID
    user_id: UserId
    bill_id: UUID
    due: date
    paid_at: datetime | None = None
    snoozed_until: datetime | None = None
    reminded_offset: int | None = None  # the most urgent reminder sent (7, 3 or 1)
    skipped_at: datetime | None = None  # the user said this one isn't happening


def _add_months(anchor: date, months: int) -> date:
    """The anchor's day ``months`` later, clamped to the end of shorter months
    (31 Jan -> 28/29 Feb -> 31 Mar)."""
    index = anchor.month - 1 + months
    year, month = anchor.year + index // 12, index % 12 + 1
    last = (date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
    return date(year, month, min(anchor.day, last))


def due_date(anchor: date, cadence: Cadence, n: int) -> date:
    """The n-th due date (n = 0 is the anchor). Always computed from the anchor, so a
    bill on the 31st comes back to the 31st after a short month."""
    match cadence:
        case Cadence.ONCE:
            if n:
                raise ValueError("a one-off bill has a single due date")
            return anchor
        case Cadence.WEEKLY:
            return anchor + timedelta(weeks=n)
        case Cadence.MONTHLY:
            return _add_months(anchor, n)
        case Cadence.YEARLY:
            return _add_months(anchor, 12 * n)


def due_dates(anchor: date, cadence: Cadence, start: date, end: date) -> list[date]:
    """Due dates in [start, end]."""
    found: list[date] = []
    n = 0
    while True:
        try:
            day = due_date(anchor, cadence, n)
        except ValueError:
            return found
        if day > end:
            return found
        if day >= start:
            found.append(day)
        n += 1


def reminder_offset(days_until: int) -> int | None:
    """Which reminder applies ``days_until`` days before a due date: the most urgent
    of 7/3/1 that has been reached (5 days before is the 7-day reminder, sent late)."""
    if days_until < 0:
        return None
    reached = [k for k in REMINDER_OFFSETS if days_until <= k]
    return min(reached) if reached else None


# --- salary -------------------------------------------------------------------------

# The payday check-in goes out from this time on payday (user's timezone).
PAYDAY_CHECKIN = time(9)

MAX_PAYER = 80


class PayRule(StrEnum):
    MONTHLY_DAY = "monthly_day"  # a day of the month, clamped to short months
    LAST_WEEKDAY = "last_weekday"  # the last Monday-to-Friday of the month
    BIWEEKLY = "biweekly"  # every 14 days from an anchor date


@dataclass(frozen=True, slots=True)
class SalarySchedule:
    """When the user is paid, and their usual salary once they've confirmed it.

    Only ever set by the user; never inferred from transactions or statements.
    """

    user_id: UserId
    rule: PayRule
    day: int | None  # 1-31, for MONTHLY_DAY
    anchor: date | None  # a known payday, for BIWEEKLY
    baseline: Money | None
    created_at: datetime
    updated_at: datetime
    payer: str | None = None  # who pays it, e.g. the employer; named on the salary rows

    def __post_init__(self) -> None:
        if self.payer is not None and not 1 <= len(self.payer) <= MAX_PAYER:
            raise ValueError(f"who pays you must be 1-{MAX_PAYER} characters")
        if (self.rule is PayRule.MONTHLY_DAY) != (self.day is not None):
            raise ValueError("a day of the month is needed exactly for monthly paydays")
        if self.day is not None and not 1 <= self.day <= 31:
            raise ValueError("day of the month must be 1-31")
        if (self.rule is PayRule.BIWEEKLY) != (self.anchor is not None):
            raise ValueError("a first payday is needed exactly for fortnightly pay")


def weekday_or_friday(day: date) -> date:
    """A Saturday or Sunday payday moves back to the Friday before."""
    return day - timedelta(days=max(0, day.weekday() - 4))


def _month_end(year: int, month: int) -> date:
    return date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)


def paydays(schedule: SalarySchedule, start: date, end: date) -> list[date]:
    """Paydays in [start, end], after moving weekend paydays to Friday."""
    found: list[date] = []
    if schedule.anchor is not None:  # BIWEEKLY
        anchor = schedule.anchor
        # Nominal dates from a little before ``start`` (a Sunday payday shifts back 2 days).
        n = (start - anchor).days // 14 - 1
        while True:
            nominal = anchor + timedelta(days=14 * n)
            if nominal - timedelta(days=2) > end:
                return found
            day = weekday_or_friday(nominal)
            if start <= day <= end:
                found.append(day)
            n += 1
    year, month = start.year, start.month
    while True:
        last = _month_end(year, month)
        if schedule.day is not None:  # MONTHLY_DAY
            nominal = date(year, month, min(schedule.day, last.day))
        else:
            nominal = last
        day = weekday_or_friday(nominal)
        if day > end:
            return found
        if day >= start:
            found.append(day)
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)


def next_payday(schedule: SalarySchedule, today: date) -> date:
    """The first payday on or after ``today``."""
    return paydays(schedule, today, today + timedelta(days=62))[0]
