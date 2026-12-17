"""What each card (or other paying wallet) paid for in a period, all at once.

The all-wallets twin of ``wallets.spend_with``, and built from the same parts, so the two
agree to the cent: confirmed, live money out as it left the wallet (what friends paid back
on a split is not taken off), per local day and currency, each converted at its day's rate;
an amount with no rate is reported, never guessed. Expenses with no wallet noted are one
more entry. One grouped query, not one per wallet.

Kept apart from ``ports.py`` (at its size limit, tests/unit/test_module_size.py): the unit of
work the app uses (``SqlUnitOfWork``) has a ``card_spend`` repository, and
``CardSpendUnitOfWork`` names it for the code that needs it.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol, cast
from uuid import UUID

from nexus.application import fx
from nexus.application.ports import DayTotal, UnitOfWork
from nexus.application.wallets import WalletSpend, home_spend
from nexus.domain.ledger import User, UserId, Wallet
from nexus.domain.wallets import PAYING_KINDS


class CardSpendRepository(Protocol):
    async def paid_with_by_wallet_day(
        self, user_id: UserId, start: datetime, end: datetime, timezone: str
    ) -> list[tuple[UUID | None, DayTotal]]:
        """Confirmed, live money out in [start, end), as it left (friends' repayments not
        taken off), per paying wallet (None: none noted), currency and local day."""
        ...


class CardSpendUnitOfWork(UnitOfWork, Protocol):
    @property
    def card_spend(self) -> CardSpendRepository: ...


@dataclass(frozen=True, slots=True)
class CardSpend:
    wallet: Wallet
    spend: WalletSpend


@dataclass(frozen=True, slots=True)
class PeriodCardSpend:
    cards: list[CardSpend]  # wallets with spending, largest first
    no_card: WalletSpend  # money out with no wallet noted


async def spend_by_wallet(
    uow: UnitOfWork, rates: fx.RateSource, user: User, start: datetime, end: datetime
) -> PeriodCardSpend:
    """Each paying wallet's spending in [start, end) in the home currency, largest first
    (only those with any), and the expenses with no wallet noted."""
    work = cast(CardSpendUnitOfWork, uow)
    home = user.home_currency
    async with work:
        wallets = {w.id: w for w in await work.ledger.list_wallets(user.id)}
        rows = await work.card_spend.paid_with_by_wallet_day(user.id, start, end, user.timezone)
    found = await fx.rates_for(rates, home, ((d.total.currency, d.day) for _, d in rows))
    cards = []
    for wallet in wallets.values():
        if wallet.kind not in PAYING_KINDS:
            continue
        spend = home_spend((d for wid, d in rows if wid == wallet.id), home, found)
        if spend.count or spend.unconverted:
            cards.append(CardSpend(wallet, spend))
    cards.sort(key=lambda c: (-c.spend.total.amount, c.wallet.name.casefold()))
    return PeriodCardSpend(cards, home_spend((d for wid, d in rows if wid is None), home, found))
