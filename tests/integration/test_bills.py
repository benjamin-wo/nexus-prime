"""Bills: reminders at 7/3/1 days, snooze, mark paid, and the next occurrence."""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application import bills as bill_cases
from nexus.application import transactions as tx_cases
from nexus.application import voice as voice_cases
from nexus.application.budgets import TELEGRAM_SEND
from nexus.application.transactions import NewTransaction
from nexus.application.users import RegisterUser, register_user
from nexus.domain.errors import InvalidInput, NotFound
from nexus.domain.ledger import Direction, User
from nexus.domain.money import Money
from nexus.domain.planning import Cadence
from nexus.infra.db.tables import jobs, transactions
from tests.integration.conftest import UowFactory

pytestmark = pytest.mark.integration

SGT = ZoneInfo("Asia/Singapore")
SGT_9AM = 1  # 01:00 UTC is 09:00 in Singapore


def at(day: date) -> datetime:
    """09:00 Singapore time on ``day``."""
    return datetime(day.year, day.month, day.day, SGT_9AM, tzinfo=UTC)


async def sgt_user(uow: UowFactory, telegram_id: int = 4242) -> User:
    registration = await register_user(
        uow(),
        RegisterUser(
            telegram_user_id=telegram_id,
            telegram_chat_id=telegram_id,
            home_currency="SGD",
            timezone="Asia/Singapore",
        ),
    )
    return registration.user


async def reminders(engine: AsyncEngine) -> list[Any]:
    async with engine.connect() as db:
        rows = await db.execute(
            select(jobs).where(jobs.c.kind == TELEGRAM_SEND).order_by(jobs.c.id)
        )
        return [r.payload for r in rows]


@pytest.mark.parametrize(
    ("preset", "said"),
    [
        ("default", "Reminder: Rent (1,800.00 SGD) is due in 7 days (Thu 15 Oct)."),
        ("direct", "Rent (1,800.00 SGD): due in 7 days (Thu 15 Oct)."),
        ("chill", "Heads up, Rent (1,800.00 SGD) is due in 7 days (Thu 15 Oct)."),
        ("hype", "Reminder: Rent (1,800.00 SGD) is due in 7 days (Thu 15 Oct)."),
        ("cheeky", "Reminder: Rent (1,800.00 SGD) is due in 7 days (Thu 15 Oct)."),  # no jokes
    ],
)
async def test_a_reminder_is_worded_for_the_voice_with_the_same_buttons(
    engine: AsyncEngine, uow: UowFactory, preset: str, said: str
) -> None:
    user = await sgt_user(uow)
    await voice_cases.set_voice(uow(), user.id, preset=preset, now=at(date(2026, 10, 1)))
    await bill_cases.add_bill(
        uow(),
        user,
        "Rent",
        date(2026, 10, 15),
        Cadence.MONTHLY,
        Money.of("1800", "SGD"),
        now=at(date(2026, 10, 1)),
    )
    assert await bill_cases.send_reminders(uow, user, now=at(date(2026, 10, 8))) == 1
    [reminder] = await reminders(engine)
    assert reminder["text"] == said
    assert [b["label"] for b in reminder["buttons"][0]] == ["Mark paid", "Snooze 1 day"]


async def test_reminders_at_7_3_1_days_once_each(engine: AsyncEngine, uow: UowFactory) -> None:
    user = await sgt_user(uow)
    due = date(2026, 10, 15)
    rent = await bill_cases.add_bill(
        uow(),
        user,
        "Rent",
        due,
        Cadence.MONTHLY,
        Money.of("1800", "SGD"),
        now=at(date(2026, 10, 1)),
    )

    async def sweep(day: date) -> int:
        return await bill_cases.send_reminders(uow, user, now=at(day))

    assert await sweep(date(2026, 10, 7)) == 0  # 8 days out
    assert await sweep(date(2026, 10, 8)) == 1  # 7 days
    assert await sweep(date(2026, 10, 8)) == 0  # not twice
    assert await sweep(date(2026, 10, 10)) == 0  # 5 days: the 7-day one was sent
    assert await sweep(date(2026, 10, 12)) == 1  # 3 days
    assert await sweep(date(2026, 10, 14)) == 1  # 1 day
    assert await sweep(date(2026, 10, 15)) == 1  # due today and still unpaid: once more
    assert await sweep(date(2026, 10, 15)) == 0  # but once only
    texts = [p["text"] for p in await reminders(engine)]
    assert texts == [
        "Reminder: Rent (1,800.00 SGD) is due in 7 days (Thu 15 Oct).",
        "Reminder: Rent (1,800.00 SGD) is due in 3 days (Thu 15 Oct).",
        "Reminder: Rent (1,800.00 SGD) is due tomorrow (Thu 15 Oct).",
        "Reminder: Rent (1,800.00 SGD) is due today (Thu 15 Oct).",
    ]
    buttons = (await reminders(engine))[0]["buttons"][0]
    assert [b["label"] for b in buttons] == ["Mark paid", "Snooze 1 day"]
    assert buttons[0]["data"].startswith("bill:paid:")
    # A reminder with buttons the user acts on: now, with a link to the bills.
    assert {(p["kind"], p["level"], p["link"]) for p in await reminders(engine)} == {
        ("bill_reminder", "now", "/accounting")
    }

    # Paid: the next month's due date takes over, with its own reminders.
    paid = await bill_cases.mark_paid(uow, user, rent.id, now=at(date(2026, 10, 15)))
    assert paid.view.due == due
    (view,) = await bill_cases.list_bills(uow, user, now=at(date(2026, 10, 15)))
    assert view.due == date(2026, 11, 15)
    assert await sweep(date(2026, 11, 8)) == 1
    # Marking it paid logged the rent once, as this month's expense; reminders never did.
    async with engine.connect() as db:
        rows = (await db.execute(select(transactions))).all()
    assert len(rows) == 1


async def test_marking_paid_logs_the_bill_in_the_months_spending(
    engine: AsyncEngine, uow: UowFactory
) -> None:
    user = await sgt_user(uow)
    rent = await bill_cases.add_bill(
        uow(),
        user,
        "Rent",
        date(2026, 10, 1),
        Cadence.MONTHLY,
        Money.of("1800", "SGD"),
        now=at(date(2026, 9, 25)),
    )
    paid = await bill_cases.mark_paid(uow, user, rent.id, now=at(date(2026, 10, 1)))
    assert paid.logged is not None and paid.already is None
    assert paid.logged.amount == Money.of("1800", "SGD")
    assert paid.logged.counterparty == "Rent"
    assert paid.message(SGT) == (
        "Marked Rent (1 Oct) as paid and logged 1,800.00 SGD in this month's spending."
    )
    async with uow() as tx:
        categories = {c.id: c.name for c in await tx.ledger.list_categories(user.id)}
    assert paid.logged.category_id is not None
    assert categories[paid.logged.category_id] == bill_cases.BILLS_CATEGORY


async def test_a_payment_that_isnt_spending_is_marked_done_but_never_logged(
    engine: AsyncEngine, uow: UowFactory
) -> None:
    user = await sgt_user(uow)
    fund = await bill_cases.add_bill(
        uow(),
        user,
        "Index fund",
        date(2026, 10, 5),
        Cadence.MONTHLY,
        Money.of("500", "SGD"),
        now=at(date(2026, 9, 25)),
        spending=False,
    )
    (listed,) = await bill_cases.list_bills(uow, user, now=at(date(2026, 9, 28)))
    assert listed.bill.spending is False

    # Its reminder offers "Mark done", not "Mark paid".
    assert await bill_cases.send_reminders(uow, user, now=at(date(2026, 9, 28))) == 1
    (reminder,) = await reminders(engine)
    assert reminder["text"] == "Reminder: Index fund (500.00 SGD) is due in 7 days (Mon 5 Oct)."
    assert [b["label"] for b in reminder["buttons"][0]] == ["Mark done", "Snooze 1 day"]

    paid = await bill_cases.mark_paid(uow, user, fund.id, now=at(date(2026, 10, 5)))
    assert paid.logged is None and paid.already is None
    assert paid.message(SGT) == (
        "Marked Index fund (5 Oct) as done. It doesn't count as spending, so nothing was logged."
    )
    async with engine.connect() as db:
        assert (await db.execute(select(transactions))).all() == []
    # Done for this month; next month's takes over.
    (view,) = await bill_cases.list_bills(uow, user, now=at(date(2026, 10, 5)))
    assert view.due == date(2026, 11, 5)


async def test_a_bill_already_in_the_ledger_isnt_logged_twice(
    engine: AsyncEngine, uow: UowFactory
) -> None:
    user = await sgt_user(uow)
    phone = await bill_cases.add_bill(
        uow(),
        user,
        "Phone",
        date(2026, 10, 5),
        Cadence.MONTHLY,
        Money.of("45", "SGD"),
        now=at(date(2026, 9, 25)),
    )
    # The bank's email already logged it the day before.
    await tx_cases.log_transaction(
        uow(),
        user.id,
        NewTransaction(
            direction=Direction.OUT,
            amount=Money.of("45", "SGD"),
            occurred_at=at(date(2026, 10, 4)),
            counterparty="Phone",
        ),
    )
    paid = await bill_cases.mark_paid(uow, user, phone.id, now=at(date(2026, 10, 5)))
    assert paid.logged is None and paid.already is not None
    assert "already in your spending: 45.00 SGD on 4 Oct" in paid.message(SGT)
    async with engine.connect() as db:
        assert len((await db.execute(select(transactions))).all()) == 1


async def test_a_bill_with_no_amount_is_logged_only_with_one(uow: UowFactory) -> None:
    user = await sgt_user(uow)
    power = await bill_cases.add_bill(
        uow(),
        user,
        "Electricity",
        date(2026, 10, 8),
        Cadence.MONTHLY,
        None,
        now=at(date(2026, 9, 25)),
    )
    water = await bill_cases.add_bill(
        uow(),
        user,
        "Water",
        date(2026, 10, 8),
        Cadence.MONTHLY,
        None,
        now=at(date(2026, 9, 25)),
    )
    unknown = await bill_cases.mark_paid(uow, user, power.id, now=at(date(2026, 10, 8)))
    assert unknown.logged is None and unknown.amount is None
    assert "no set amount" in unknown.message(SGT)
    given = await bill_cases.mark_paid(
        uow, user, water.id, now=at(date(2026, 10, 8)), amount=Money.of("38.20", "SGD")
    )
    assert given.logged is not None and given.logged.amount == Money.of("38.20", "SGD")
    with pytest.raises(InvalidInput, match="more than zero"):
        await bill_cases.mark_paid(
            uow, user, water.id, now=at(date(2026, 10, 9)), amount=Money.of("0", "SGD")
        )


async def test_a_late_bill_gets_the_most_urgent_reminder_only(
    engine: AsyncEngine, uow: UowFactory
) -> None:
    user = await sgt_user(uow)
    today = date(2026, 10, 13)
    await bill_cases.add_bill(
        uow(), user, "Water", date(2026, 10, 15), Cadence.ONCE, None, now=at(today)
    )
    assert await bill_cases.send_reminders(uow, user, now=at(today)) == 1
    assert [p["text"] for p in await reminders(engine)] == [
        "Reminder: Water is due in 2 days (Thu 15 Oct)."
    ]


async def test_snooze_holds_then_reminds_again(engine: AsyncEngine, uow: UowFactory) -> None:
    user = await sgt_user(uow)
    bill = await bill_cases.add_bill(
        uow(), user, "Phone", date(2026, 10, 20), Cadence.MONTHLY, None, now=at(date(2026, 10, 1))
    )
    assert await bill_cases.send_reminders(uow, user, now=at(date(2026, 10, 17))) == 1
    await bill_cases.snooze(uow, user, bill.id, now=at(date(2026, 10, 17)))
    later_that_day = at(date(2026, 10, 17)) + timedelta(hours=6)
    assert await bill_cases.send_reminders(uow, user, now=later_that_day) == 0
    (view,) = await bill_cases.list_bills(uow, user, now=later_that_day)
    assert view.snoozed(later_that_day)
    assert (
        await bill_cases.send_reminders(uow, user, now=at(date(2026, 10, 18)) + timedelta(hours=1))
        == 1
    )
    assert len(await reminders(engine)) == 2


async def test_overdue_bills_roll_on_after_a_week(uow: UowFactory) -> None:
    user = await sgt_user(uow)
    await bill_cases.add_bill(
        uow(), user, "Gym", date(2026, 10, 5), Cadence.MONTHLY, None, now=at(date(2026, 10, 1))
    )
    (view,) = await bill_cases.list_bills(uow, user, now=at(date(2026, 10, 9)))
    assert view.due == date(2026, 10, 5) and view.days_until == -4
    assert bill_cases.describe_due(view) == "overdue since Mon 5 Oct"
    (view,) = await bill_cases.list_bills(uow, user, now=at(date(2026, 10, 13)))
    assert view.due == date(2026, 11, 5)


async def test_one_off_bill_disappears_once_paid(uow: UowFactory) -> None:
    user = await sgt_user(uow)
    bill = await bill_cases.add_bill(
        uow(), user, "Passport", date(2026, 10, 20), Cadence.ONCE, None, now=at(date(2026, 10, 1))
    )
    await bill_cases.mark_paid(uow, user, bill.id, now=at(date(2026, 10, 2)))
    assert await bill_cases.list_bills(uow, user, now=at(date(2026, 10, 2))) == []
    with pytest.raises(InvalidInput, match="nothing left"):
        await bill_cases.mark_paid(uow, user, bill.id, now=at(date(2026, 10, 3)))


async def test_bills_are_private(uow: UowFactory) -> None:
    user = await sgt_user(uow)
    other = await sgt_user(uow, 5151)
    bill = await bill_cases.add_bill(
        uow(), user, "Rent", date(2026, 10, 20), Cadence.MONTHLY, None, now=at(date(2026, 10, 1))
    )
    for act in (bill_cases.mark_paid, bill_cases.snooze):
        with pytest.raises(NotFound):
            await act(uow, other, bill.id, now=at(date(2026, 10, 2)))
    with pytest.raises(NotFound):
        await bill_cases.remove_bill(uow(), other.id, bill.id, now=at(date(2026, 10, 2)))
    assert await bill_cases.list_bills(uow, other, now=at(date(2026, 10, 2))) == []
    await bill_cases.remove_bill(uow(), user.id, bill.id, now=at(date(2026, 10, 2)))
    assert await bill_cases.list_bills(uow, user, now=at(date(2026, 10, 2))) == []


async def test_bill_validation(uow: UowFactory) -> None:
    user = await sgt_user(uow)
    now = at(date(2026, 10, 1))
    with pytest.raises(InvalidInput, match="already passed"):
        await bill_cases.add_bill(uow(), user, "Old", date(2026, 9, 1), Cadence.ONCE, None, now=now)
    with pytest.raises(InvalidInput, match="name"):
        await bill_cases.add_bill(uow(), user, "  ", date(2026, 10, 9), Cadence.ONCE, None, now=now)


async def test_nothing_is_sent_on_the_day_once_it_is_paid_or_skipped(
    engine: AsyncEngine, uow: UowFactory
) -> None:
    user = await sgt_user(uow)
    paid = await bill_cases.add_bill(
        uow(), user, "Water", date(2026, 10, 15), Cadence.ONCE, None, now=at(date(2026, 10, 1))
    )
    skipped = await bill_cases.add_bill(
        uow(), user, "Gym", date(2026, 10, 15), Cadence.ONCE, None, now=at(date(2026, 10, 1))
    )
    assert await bill_cases.send_reminders(uow, user, now=at(date(2026, 10, 14))) == 2
    await bill_cases.mark_paid(uow, user, paid.id, now=at(date(2026, 10, 14)), amount=None)
    await bill_cases.skip(uow, user, skipped.id, now=at(date(2026, 10, 14)))
    assert await bill_cases.send_reminders(uow, user, now=at(date(2026, 10, 15))) == 0
    assert len(await reminders(engine)) == 2


async def test_the_day_reminder_waits_for_a_snooze_and_goes_again_after_it(
    engine: AsyncEngine, uow: UowFactory
) -> None:
    user = await sgt_user(uow)
    bill = await bill_cases.add_bill(
        uow(), user, "Phone", date(2026, 10, 15), Cadence.ONCE, None, now=at(date(2026, 10, 1))
    )
    assert await bill_cases.send_reminders(uow, user, now=at(date(2026, 10, 15))) == 1
    await bill_cases.snooze(uow, user, bill.id, now=at(date(2026, 10, 15)))
    assert await bill_cases.send_reminders(uow, user, now=at(date(2026, 10, 15))) == 0
    assert len(await reminders(engine)) == 1
