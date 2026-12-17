"""One colour per category, the same on every screen.

The four categories the user spent most on over the last 90 days take the four colours in
order; every other category, and every one with no spending in that window, has none (the
screens draw those in the neutral stone). Spending is counted exactly as the money
summary counts it: money out in the home currency, no transfers, no income.
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from nexus.application import transactions as tx_cases
from nexus.application.fx import RateSource
from nexus.application.ports import UnitOfWork
from nexus.domain.ledger import User

COLOURS = 4
WINDOW_DAYS = 90


async def category_colours(
    uow: UnitOfWork, rates: RateSource, user: User, today: date
) -> dict[str, int]:
    """Category name -> colour slot (1 to 4) for the user's biggest spending categories.

    The window is the 90 days ending with ``today`` (the user's local day). The largest
    total gets 1; equal totals go by name, ignoring case."""
    zone = ZoneInfo(user.timezone)
    start = datetime.combine(today - timedelta(days=WINDOW_DAYS - 1), time(), tzinfo=zone)
    end = datetime.combine(today + timedelta(days=1), time(), tzinfo=zone)
    summary = await tx_cases.summarize_in_home(uow, rates, user, start, end)
    spent = [
        c
        for c in summary.spending_by_category
        if c.category_name is not None and c.total.amount > 0
    ]
    spent.sort(key=lambda c: (-c.total.amount, (c.category_name or "").casefold()))
    return {
        c.category_name: slot for slot, c in enumerate(spent[:COLOURS], start=1) if c.category_name
    }
