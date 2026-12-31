"""The cash-flow calendar: net money movement per day, in the home currency.

Days so far show what was logged. Days ahead show what's expected: scheduled payments,
spending or not (unless already marked paid, done or skipped), tracked subscriptions, payday,
and money set aside each payday for a trip. It shows movement only, never a
balance: Nexus doesn't know what's in the user's accounts.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from enum import StrEnum
from uuid import UUID
from zoneinfo import ZoneInfo

from nexus.application import fx
from nexus.application import scheduled_moves as moves
from nexus.application.fx import RateSource
from nexus.application.ports import UnitOfWork
from nexus.domain.errors import InvalidInput
from nexus.domain.ledger import Direction, User
from nexus.domain.money import Money
from nexus.domain.planning import OVERDUE_GRACE, Bill, due_dates, paydays
from nexus.domain.recurring import SubscriptionStatus, next_charge

type UowFactory = Callable[[], UnitOfWork]

MAX_DAYS = 62  # about two months per request


class ExpectedKind(StrEnum):
    BILL = "bill"
    MOVE = "move"  # a scheduled move to one of the user's wallets: out of the main account
    SUBSCRIPTION = "subscription"
    SALARY = "salary"
    TRIP = "trip"  # money set aside for a trip, on each payday before it


@dataclass(frozen=True, slots=True)
class Expected:
    kind: ExpectedKind
    name: str
    direction: Direction
    amount: Money | None  # None when the amount isn't known (a bill without one)
    home: Money | None  # in the home currency; None if unknown or no rate
    # Whether it counts as spending (against budgets) once it happens: a bill that does, a
    # subscription. Not a move to the user's own wallet, a trip set-aside or income.
    spending: bool
    # Set when a bill fell due on this earlier day and is still neither paid nor skipped: it is
    # shown (and counted) on the day it is looked at, as due now.
    overdue_since: date | None = None


@dataclass(frozen=True, slots=True)
class CashDay:
    day: date
    money_in: Money  # logged, in the home currency
    money_out: Money
    expected: list[Expected] = field(default_factory=list)

    @property
    def net(self) -> Money:
        return self.money_in - self.money_out

    @property
    def expected_net(self) -> Money:
        total = Money.zero(self.money_in.currency)
        for e in self.expected:
            if e.home is None:
                continue
            if e.direction is Direction.IN:
                total = total + e.home
            elif e.direction is Direction.OUT:
                total = total - e.home
        return total


@dataclass(frozen=True, slots=True)
class CashFlow:
    start: date
    end: date  # inclusive
    today: date
    currency: str
    days: list[CashDay]
    unconverted: list[Money]  # logged foreign amounts with no rate, left out of the days

    @property
    def logged_in(self) -> Money:
        return _sum((d.money_in for d in self.days), self.currency)

    @property
    def logged_out(self) -> Money:
        return _sum((d.money_out for d in self.days), self.currency)

    @property
    def expected_in(self) -> Money:
        return _sum(self._expected(Direction.IN), self.currency)

    @property
    def expected_out(self) -> Money:
        return _sum(self._expected(Direction.OUT), self.currency)

    def _expected(self, direction: Direction) -> list[Money]:
        return [
            e.home
            for d in self.days
            for e in d.expected
            if e.direction is direction and e.home is not None
        ]

    @property
    def unknown_amounts(self) -> int:
        """Expected items without a known amount (they're listed, not counted)."""
        return sum(1 for d in self.days for e in d.expected if e.home is None)


def _sum(amounts: Iterable[Money], currency: str) -> Money:
    total = Money.zero(currency)
    for m in amounts:
        total = total + m
    return total


async def cash_flow(
    uow: UowFactory, rates: RateSource, user: User, start: date, end: date, *, now: datetime
) -> CashFlow:
    if end < start:
        raise InvalidInput("the end date is before the start date")
    if (end - start).days + 1 > MAX_DAYS:
        raise InvalidInput(f"show at most {MAX_DAYS} days at a time")
    tz = ZoneInfo(user.timezone)
    home = user.home_currency
    today = now.astimezone(tz).date()
    zero = Money.zero(home)
    days = {start + timedelta(days=n): [zero, zero] for n in range((end - start).days + 1)}

    # What happened, up to today.
    unconverted: list[Money] = []
    last_logged = min(end, today)
    if start <= last_logged:
        async with uow() as tx:
            totals = await tx.ledger.totals_by_day(
                user.id,
                datetime.combine(start, time(), tzinfo=tz),
                datetime.combine(last_logged + timedelta(days=1), time(), tzinfo=tz),
                user.timezone,
                net=False,  # cash flow is money as it moved
            )
        found = await fx.rates_for(rates, home, ((t.total.currency, t.day) for t in totals))
        for t in totals:
            if t.direction is Direction.MOVE:
                continue  # between the user's own wallets: neither money in nor out
            amount = fx.convert(t.total, t.day, home, found).home
            if amount is None:
                unconverted.append(t.total)
                continue
            slot = days[t.day]
            index = 0 if t.direction is Direction.IN else 1
            slot[index] = slot[index] + amount

    # What's expected, from today on.
    expected: dict[date, list[Expected]] = {d: [] for d in days}
    first_ahead = max(start, today)
    if first_ahead <= end:
        for day, item in await expected_between(uow, rates, user, first_ahead, end, now=now):
            expected[day].append(item)

    return CashFlow(
        start=start,
        end=end,
        today=today,
        currency=home,
        days=[
            CashDay(d, money_in, money_out, sorted(expected[d], key=lambda e: e.name))
            for d, (money_in, money_out) in days.items()
        ],
        unconverted=unconverted,
    )


async def expected_between(
    uow: UowFactory, rates: RateSource, user: User, start: date, end: date, *, now: datetime
) -> list[tuple[date, Expected]]:
    """What's expected on each day of [start, end] (not before today), with ``home`` set
    where the amount is known and has a rate (today's). Scheduled payments already marked
    paid or skipped are left out, and payday only from tomorrow on: today's may already be
    logged. A bill that fell due within the last week (as far back as the bills list counts
    as overdue) and is still open is expected today, with ``overdue_since``, once: when the
    range takes in today."""
    today = now.astimezone(ZoneInfo(user.timezone)).date()
    found = await _expected(uow, user, start, end, today)
    wanted = {(e.amount.currency, today) for _, e in found if e.amount is not None}
    rated = await fx.rates_for(rates, user.home_currency, wanted)
    return [
        (
            day,
            Expected(
                e.kind,
                e.name,
                e.direction,
                e.amount,
                fx.convert(e.amount, today, user.home_currency, rated).home
                if e.amount is not None
                else None,
                spending=e.spending,
                overdue_since=e.overdue_since,
            ),
        )
        for day, e in found
    ]


async def _expected(
    uow: UowFactory, user: User, start: date, end: date, today: date
) -> list[tuple[date, Expected]]:
    found: list[tuple[date, Expected]] = []
    async with uow() as tx:
        bills = await tx.planning.list_bills(user.id)
        wallets = {w.id: w for w in await tx.ledger.list_wallets(user.id)}
        paid: set[tuple[UUID, date]] = set()  # marked paid or done, or skipped
        # Late ones are looked for only when the range takes in today; the bills list counts
        # a due date as overdue for a week, so that is as far back as they are.
        late_from = today - OVERDUE_GRACE if start <= today <= end else today
        before = min(start, today)  # what the range itself already lists from `start` on
        overdue: list[tuple[Bill, date]] = []
        for bill in bills:
            for o in await tx.planning.occurrences(user.id, bill.id, min(start, late_from)):
                if o.paid_at is not None or o.skipped_at is not None:
                    paid.add((bill.id, o.due))
            for due in due_dates(bill.anchor, bill.cadence, late_from, before - timedelta(days=1)):
                if (bill.id, due) in paid:
                    continue
                wallet = wallets.get(bill.wallet_id) if bill.wallet_id else None
                if (  # a move that is already logged was made, just never marked
                    wallet is not None
                    and bill.amount is not None
                    and await moves.find_matching_move(
                        tx.ledger,
                        user.id,
                        to_wallet_id=wallet.id,
                        amount=bill.amount,
                        due=due,
                        tz=ZoneInfo(user.timezone),
                    )
                ):
                    continue
                overdue.append((bill, due))
        subscriptions = await tx.planning.list_subscriptions(user.id)
        schedule = await tx.planning.get_salary_schedule(user.id)
        trips = [t for t in await tx.trips.list_trips(user.id) if t.set_aside is not None]

    def expected_bill(bill: Bill, late: date | None = None) -> Expected:
        # A scheduled move is still money out of the main account, so it is counted like a bill.
        wallet = wallets.get(bill.wallet_id) if bill.wallet_id else None
        return Expected(
            ExpectedKind.MOVE if wallet else ExpectedKind.BILL,
            f"{bill.name} → {wallet.name}" if wallet else bill.name,
            Direction.OUT,
            bill.amount,
            None,
            spending=bill.spending and wallet is None,  # a move to a wallet is never spending
            overdue_since=late,
        )

    for bill in bills:
        for due in due_dates(bill.anchor, bill.cadence, start, end):
            if (bill.id, due) not in paid:
                found.append((due, expected_bill(bill)))
    for bill, due in overdue:
        found.append((today, expected_bill(bill, due)))
    for sub in subscriptions:
        if sub.status is not SubscriptionStatus.ACTIVE:
            continue
        charge = next_charge(sub.cadence, sub.last_charged_on)
        while charge <= end:
            if charge >= start and charge > sub.last_charged_on:
                found.append(
                    (
                        charge,
                        Expected(
                            ExpectedKind.SUBSCRIPTION,
                            sub.name,
                            Direction.OUT,
                            sub.amount,
                            None,
                            spending=True,
                        ),
                    )
                )
            charge = next_charge(sub.cadence, charge)
    if schedule is not None:
        for payday in paydays(schedule, start, end):
            # Today's payday may already be logged: it's shown as expected from
            # tomorrow on, and as what happened today.
            if payday > today:
                found.append(
                    (
                        payday,
                        Expected(
                            ExpectedKind.SALARY,
                            "Salary",
                            Direction.IN,
                            schedule.baseline,
                            None,
                            spending=False,
                        ),
                    )
                )
            for trip in trips:
                if today < payday < trip.start:
                    found.append(
                        (
                            payday,
                            Expected(
                                ExpectedKind.TRIP,
                                f"Set aside for {trip.destination}",
                                Direction.OUT,
                                trip.set_aside,
                                None,
                                spending=False,  # set aside, not spent
                            ),
                        )
                    )
    return found
