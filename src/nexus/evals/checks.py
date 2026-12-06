"""What an evaluation case expects of the data afterwards. Each check reads the
user's data through the use cases and says, in words, what it looked for."""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, time
from decimal import Decimal, InvalidOperation
from typing import Protocol
from uuid import UUID
from zoneinfo import ZoneInfo

from nexus.application import memory as memory_cases
from nexus.application import notifications as notification_cases
from nexus.application import splits as split_cases
from nexus.application import transactions as tx_cases
from nexus.application import voice as voice_cases
from nexus.application import wallets as wallet_cases
from nexus.application.categories import list_categories
from nexus.application.category_rules import list_rules
from nexus.application.ports import LedgerQuery, UnitOfWork
from nexus.domain.ledger import Transaction, User

type UowFactory = Callable[[], UnitOfWork]


@dataclass(frozen=True, slots=True)
class World:
    """The case's user after the conversation, and what was there before it."""

    uow: UowFactory
    user: User
    seeded: frozenset[UUID]  # transaction ids from the seed
    # For a case where the user was added to someone else's Japan trip: its owner and id.
    owner: User | None = None
    trip_id: UUID | None = None

    async def transactions(self) -> list[Transaction]:
        page = await tx_cases.list_ledger(
            self.uow(), self.user.id, LedgerQuery(include_deleted=True, limit=500)
        )
        return page.items

    async def category_names(self) -> dict[UUID, str]:
        cats = await list_categories(self.uow(), self.user.id)
        return {c.id: c.name for c in cats}

    def local_day(self, tx: Transaction) -> date:
        return tx.occurred_at.astimezone(ZoneInfo(self.user.timezone)).date()


# A number as people write it in a reply: "4,798.00", "4798", "2,308.42", "62.13".
_NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")


def mentions_amount(reply: str, amount: str | Decimal) -> bool:
    """Whether the reply states this figure exactly: "4,798", "4798.00" and "SGD 4,798.00" all
    state 4798.00. The sign is ignored ("short by 1,672.78" states -1672.78). A figure
    rounded to a whole number ("about 5,301" for 5300.64) is a different figure."""
    try:
        wanted = abs(Decimal(str(amount).replace(",", "")))
    except InvalidOperation:
        return False
    return any(Decimal(m.group().replace(",", "")) == wanted for m in _NUMBER.finditer(reply))


class Check(Protocol):
    def describe(self) -> str: ...

    async def holds(self, world: World) -> bool: ...


def _one_of(value: str | None, wanted: str | tuple[str, ...] | None) -> bool:
    if wanted is None:
        return True
    options = (wanted,) if isinstance(wanted, str) else wanted
    return value is not None and value.casefold() in {o.casefold() for o in options}


def _mentions(tx: Transaction, text: str | None) -> bool:
    if text is None:
        return True
    haystack = f"{tx.counterparty or ''} {tx.notes or ''}".casefold()
    return text.casefold() in haystack


@dataclass(frozen=True, slots=True)
class Logged:
    """A new, live transaction like this exists."""

    amount: str
    merchant: str | None = None  # found in the merchant or notes, any case
    category: str | tuple[str, ...] | None = None
    currency: str = "SGD"
    day: date | None = None
    direction: str = "out"

    def describe(self) -> str:
        parts = [f"{self.direction} {self.amount} {self.currency}"]
        if self.merchant:
            parts.append(f"mentioning {self.merchant!r}")
        if self.category:
            parts.append(f"in {self.category}")
        if self.day:
            parts.append(f"on {self.day}")
        return "logged " + ", ".join(parts)

    async def holds(self, world: World) -> bool:
        names = await world.category_names()
        for tx in await world.transactions():
            if tx.id in world.seeded or tx.is_deleted:
                continue
            if (
                tx.direction.value == self.direction
                and tx.amount.amount == Decimal(self.amount)
                and tx.amount.currency == self.currency
                and _mentions(tx, self.merchant)
                and _one_of(names.get(tx.category_id) if tx.category_id else None, self.category)
                and (self.day is None or world.local_day(tx) == self.day)
            ):
                return True
        return False


@dataclass(frozen=True, slots=True)
class Moved:
    """A new, live transfer between two of the user's wallets like this exists."""

    amount: str
    to_wallet: str
    from_wallet: str = "Main account"
    currency: str = "SGD"

    def describe(self) -> str:
        return (
            f"transferred {self.amount} {self.currency} from {self.from_wallet} to {self.to_wallet}"
        )

    async def holds(self, world: World) -> bool:
        wallets = await wallet_cases.list_wallets(world.uow(), world.user.id)
        names = {w.id: w.name.casefold() for w in wallets}
        route = (self.from_wallet.casefold(), self.to_wallet.casefold())
        for tx in await world.transactions():
            if tx.id in world.seeded or tx.is_deleted or not tx.is_move:
                continue
            ends = (
                names.get(tx.from_wallet_id or UUID(int=0)),
                names.get(tx.to_wallet_id or UUID(int=0)),
            )
            if (
                tx.amount.amount == Decimal(self.amount)
                and tx.amount.currency == self.currency
                and ends == route
            ):
                return True
        return False


@dataclass(frozen=True, slots=True)
class PaidWith:
    """A new, live expense like this was paid with this wallet (None: with nothing)."""

    amount: str
    wallet: str | None
    merchant: str | None = None
    currency: str = "SGD"

    def describe(self) -> str:
        where = f" mentioning {self.merchant!r}" if self.merchant else ""
        return f"expense {self.amount} {self.currency}{where} paid with {self.wallet or 'nothing'}"

    async def holds(self, world: World) -> bool:
        wallets = await wallet_cases.list_wallets(world.uow(), world.user.id)
        names = {w.id: w.name.casefold() for w in wallets}
        wanted = self.wallet.casefold() if self.wallet else None
        for tx in await world.transactions():
            if tx.id in world.seeded or tx.is_deleted or tx.direction.value != "out":
                continue
            paid = names.get(tx.paid_with_wallet_id) if tx.paid_with_wallet_id else None
            if (
                tx.amount.amount == Decimal(self.amount)
                and tx.amount.currency == self.currency
                and _mentions(tx, self.merchant)
                and paid == wanted
            ):
                return True
        return False


@dataclass(frozen=True, slots=True)
class UsualCardIs:
    """The user's usual card is this wallet (None: they have none)."""

    wallet: str | None

    def describe(self) -> str:
        return f"usual card is {self.wallet}" if self.wallet else "no usual card"

    async def holds(self, world: World) -> bool:
        async with world.uow() as tx:
            user = await tx.ledger.get_user(world.user.id)
            wallets = await tx.ledger.list_wallets(world.user.id)
        usual = user.usual_card_wallet_id if user else None
        name = next((w.name for w in wallets if w.id == usual), None)
        if self.wallet is None:
            return name is None
        return name is not None and name.casefold() == self.wallet.casefold()


@dataclass(frozen=True, slots=True)
class NotSpent:
    """No new, live expense or income of this amount exists (a move of it is fine)."""

    amount: str

    def describe(self) -> str:
        return f"no expense or income of {self.amount}"

    async def holds(self, world: World) -> bool:
        return not any(
            tx.id not in world.seeded
            and not tx.is_deleted
            and not tx.is_move
            and tx.amount.amount == Decimal(self.amount)
            for tx in await world.transactions()
        )


@dataclass(frozen=True, slots=True)
class NotLogged:
    """No new, live transaction like this exists (undone, corrected or never made)."""

    amount: str
    merchant: str | None = None
    day: date | None = None

    def describe(self) -> str:
        where = f" mentioning {self.merchant!r}" if self.merchant else ""
        when = f" on {self.day}" if self.day else ""
        return f"no live {self.amount}{where}{when}"

    async def holds(self, world: World) -> bool:
        return not any(
            tx.id not in world.seeded
            and not tx.is_deleted
            and tx.amount.amount == Decimal(self.amount)
            and _mentions(tx, self.merchant)
            and (self.day is None or world.local_day(tx) == self.day)
            for tx in await world.transactions()
        )


@dataclass(frozen=True, slots=True)
class Changed:
    """The seeded transaction at this merchant on this day now looks like this."""

    merchant: str
    day: date
    amount: str | None = None
    category: str | tuple[str, ...] | None = None
    new_day: date | None = None

    def describe(self) -> str:
        what = []
        if self.amount:
            what.append(f"amount {self.amount}")
        if self.category:
            what.append(f"category {self.category}")
        if self.new_day:
            what.append(f"day {self.new_day}")
        return f"{self.merchant} on {self.day} changed to " + ", ".join(what)

    async def holds(self, world: World) -> bool:
        names = await world.category_names()
        for tx in await world.transactions():
            if tx.id not in world.seeded or tx.is_deleted or not _mentions(tx, self.merchant):
                continue
            if self.new_day is None and world.local_day(tx) != self.day:
                continue
            if self.new_day is not None and world.local_day(tx) != self.new_day:
                continue
            if self.amount is not None and tx.amount.amount != Decimal(self.amount):
                continue
            category = names.get(tx.category_id) if tx.category_id else None
            if self.category is not None and not _one_of(category, self.category):
                continue
            return True
        return False


@dataclass(frozen=True, slots=True)
class Deleted:
    merchant: str
    day: date

    def describe(self) -> str:
        return f"{self.merchant} on {self.day} deleted"

    async def holds(self, world: World) -> bool:
        return any(
            tx.is_deleted and _mentions(tx, self.merchant) and world.local_day(tx) == self.day
            for tx in await world.transactions()
        )


@dataclass(frozen=True, slots=True)
class Owes:
    """What this person still owes the user, across their open IOUs."""

    name: str
    amount: str

    def describe(self) -> str:
        return f"{self.name} owes {self.amount}"

    async def holds(self, world: World) -> bool:
        ious = await split_cases.list_open_ious(world.uow(), world.user.id)
        theirs = [
            i.outstanding.amount
            for i in ious
            if i.split.participant_name.casefold() == self.name.casefold()
        ]
        owed = sum(theirs, Decimal(0))
        return owed == Decimal(self.amount)


@dataclass(frozen=True, slots=True)
class BudgetIs:
    category: str | None  # None: the overall budget
    amount: str | None  # None: there's no such budget

    def describe(self) -> str:
        which = self.category or "overall"
        return f"{which} budget is {self.amount}" if self.amount else f"no {which} budget"

    async def holds(self, world: World) -> bool:
        names = await world.category_names()
        async with world.uow() as tx:
            budgets = await tx.planning.list_budgets(world.user.id)
        for b in budgets:
            name = names.get(b.category_id) if b.category_id else None
            same = (name or "").casefold() == (self.category or "").casefold()
            if same:
                return self.amount is not None and b.limit.amount == Decimal(self.amount)
        return self.amount is None


@dataclass(frozen=True, slots=True)
class BillIs:
    name: str
    amount: str | None = None
    due: date | None = None
    exists: bool = True
    paid_on: date | None = None  # this due date is marked paid
    spending: bool | None = None  # counts as spending

    def describe(self) -> str:
        if not self.exists:
            return f"no bill called {self.name}"
        extra = (
            "" if self.spending is None else " (spending)" if self.spending else " (not spending)"
        )
        extra += f" of {self.amount}" if self.amount else ""
        extra += f" due {self.due}" if self.due else ""
        extra += f", {self.paid_on} marked paid" if self.paid_on else ""
        return f"a bill {self.name}{extra}"

    async def holds(self, world: World) -> bool:
        async with world.uow() as tx:
            bills = [
                b
                for b in await tx.planning.list_bills(world.user.id)
                if b.archived_at is None and self.name.casefold() in b.name.casefold()
            ]
            if not self.exists:
                return not bills
            for bill in bills:
                if self.amount is not None and (
                    bill.amount is None or bill.amount.amount != Decimal(self.amount)
                ):
                    continue
                if self.due is not None and bill.anchor != self.due:
                    continue
                if self.spending is not None and bill.spending != self.spending:
                    continue
                if self.paid_on is not None:
                    occurrences = await tx.planning.occurrences(
                        world.user.id, bill.id, self.paid_on
                    )
                    if not any(o.due == self.paid_on and o.paid_at for o in occurrences):
                        continue
                return True
        return False


@dataclass(frozen=True, slots=True)
class RuleIs:
    pattern: str
    category: str | None  # None: no active rule for the pattern

    def describe(self) -> str:
        if self.category is None:
            return f"no rule for {self.pattern!r}"
        return f"rule {self.pattern!r} → {self.category}"

    async def holds(self, world: World) -> bool:
        for view in await list_rules(world.uow(), world.user.id):
            if view.rule.pattern == self.pattern.casefold():
                return (
                    self.category is not None
                    and view.category.name.casefold() == self.category.casefold()
                )
        return self.category is None


@dataclass(frozen=True, slots=True)
class CategoryIs:
    name: str
    present: bool  # False: there's no such category

    def describe(self) -> str:
        return f"category {self.name} {'present' if self.present else 'absent'}"

    async def holds(self, world: World) -> bool:
        cats = await list_categories(world.uow(), world.user.id)
        found = any(c.name.casefold() == self.name.casefold() for c in cats)
        return found is self.present


@dataclass(frozen=True, slots=True)
class PayIs:
    day: int | None = None
    usual: str | None = None
    payer: str | None = None

    def describe(self) -> str:
        if self.payer:
            return f"paid by {self.payer}"
        return f"paid on day {self.day}" if self.day else f"usual salary {self.usual}"

    async def holds(self, world: World) -> bool:
        async with world.uow() as tx:
            schedule = await tx.planning.get_salary_schedule(world.user.id)
        if schedule is None:
            return False
        if self.day is not None and schedule.day != self.day:
            return False
        if (
            self.payer is not None
            and self.payer.casefold() not in (schedule.payer or "").casefold()
        ):
            return False
        return self.usual is None or (
            schedule.baseline is not None and schedule.baseline.amount == Decimal(self.usual)
        )


@dataclass(frozen=True, slots=True)
class UpdatesAre:
    frequency: str
    at: str | None = None  # the daily summary's time, HH:MM

    def describe(self) -> str:
        return f"Telegram updates {self.frequency}" + (f" at {self.at}" if self.at else "")

    async def holds(self, world: World) -> bool:
        settings = await notification_cases.get_settings(world.uow(), world.user.id)
        if self.at is not None and settings.daily_at.strftime("%H:%M") != self.at:
            return False
        return settings.frequency.value == self.frequency


@dataclass(frozen=True, slots=True)
class VoiceIs:
    """How the user asked Nexus to talk, as saved. What is left out isn't checked; a tuple
    is any of."""

    preset: str | tuple[str, ...] | None = None
    emoji: str | tuple[str, ...] | None = None
    length: str | tuple[str, ...] | None = None
    humour: str | tuple[str, ...] | None = None

    def describe(self) -> str:
        wanted = {
            "preset": self.preset,
            "emoji": self.emoji,
            "length": self.length,
            "humour": self.humour,
        }
        return "voice " + ", ".join(f"{k} {v}" for k, v in wanted.items() if v is not None)

    async def holds(self, world: World) -> bool:
        voice = await voice_cases.get_voice(world.uow(), world.user.id)
        return (
            _one_of(voice.preset.value, self.preset)
            and _one_of(voice.emoji.value, self.emoji)
            and _one_of(voice.length.value, self.length)
            and _one_of(voice.humour.value, self.humour)
        )


@dataclass(frozen=True, slots=True)
class MarketAlertsAre:
    """The stock market alert settings: the size of a big move (%), the morning summary
    on or off. What is left out isn't checked."""

    move_percent: str | None = None
    summary: bool | None = None

    def describe(self) -> str:
        parts = []
        if self.move_percent is not None:
            parts.append(f"big moves at {self.move_percent}%")
        if self.summary is not None:
            parts.append(f"morning summary {'on' if self.summary else 'off'}")
        return "market alerts: " + ", ".join(parts)

    async def holds(self, world: World) -> bool:
        settings = await notification_cases.get_settings(world.uow(), world.user.id)
        if self.move_percent is not None and settings.move_alert_percent != Decimal(
            self.move_percent
        ):
            return False
        return self.summary is None or settings.market_summary is self.summary


@dataclass(frozen=True, slots=True)
class KeepFreshIs:
    """The user's open plan for a stock is (or is not) set to be refreshed by itself."""

    symbol: str
    on: bool

    def describe(self) -> str:
        return f"{self.symbol} plan keep fresh {'on' if self.on else 'off'}"

    async def holds(self, world: World) -> bool:
        async with world.uow() as tx:
            plans = await tx.investments.list_plans(world.user.id, symbol=self.symbol)
        return bool(plans) and plans[0].keep_fresh is self.on


@dataclass(frozen=True, slots=True)
class Remembers:
    """Some memory mentions ``text`` (or, with ``present=False``, none does)."""

    text: str
    present: bool = True

    def describe(self) -> str:
        return f"{'a' if self.present else 'no'} memory mentioning {self.text!r}"

    async def holds(self, world: World) -> bool:
        found = await memory_cases.list_memories(world.uow(), world.user.id)
        mentioned = any(self.text.casefold() in m.text.casefold() for m in found)
        return mentioned is self.present


@dataclass(frozen=True, slots=True)
class Booked:
    """An itinerary entry like this is on the seeded Tokyo trip (or any trip)."""

    title: str  # found in its title, any case
    reference: str | None = None
    booked_via: str | None = None
    starts: date | None = None
    cost: str | None = None  # the amount, in any currency
    absent: tuple[str, ...] = ()  # text that must not be stored anywhere in it
    scheduled: bool | None = None  # on a day (True), or a place to visit without one
    ends: time | None = None  # the time it ends

    def describe(self) -> str:
        parts = [f"an itinerary entry '{self.title}'"]
        if self.starts:
            parts.append(f"from {self.starts}")
        if self.ends:
            parts.append(f"ending at {self.ends:%H:%M}")
        if self.reference:
            parts.append(f"ref {self.reference}")
        if self.booked_via:
            parts.append(f"booked on {self.booked_via}")
        if self.cost:
            parts.append(f"costing {self.cost}")
        if self.absent:
            parts.append("without " + ", ".join(self.absent))
        if self.scheduled is False:
            parts.append("as a place to visit, not on a day")
        return ", ".join(parts)

    async def holds(self, world: World) -> bool:
        async with world.uow() as tx:
            bookings = await tx.trips.list_bookings(world.user.id)
        for b in bookings:
            d = b.draft
            if b.trip_id is None or self.title.casefold() not in d.title.casefold():
                continue
            if self.reference and (d.reference or "").replace(" ", "") != self.reference:
                continue
            if (
                self.booked_via
                and self.booked_via.casefold() not in (d.booked_via or "").casefold()
            ):
                continue
            if self.starts and d.starts != self.starts:
                continue
            if self.scheduled is not None and b.scheduled != self.scheduled:
                continue
            if self.ends and d.ends_at != self.ends:
                continue
            if self.cost and (b.cost is None or b.cost.amount != Decimal(self.cost)):
                continue
            stored = str(d.as_dict()).casefold()
            if any(a.casefold() in stored for a in self.absent):
                continue
            return True
        return False


@dataclass(frozen=True, slots=True)
class Covered:
    """Cover or a document like this is on a trip."""

    name: str  # found in its name, any case
    kind: str | None = None
    reference: str | None = None
    phone: str | None = None
    cost: str | None = None  # the amount, in any currency

    def describe(self) -> str:
        parts = [f"cover or a document '{self.name}'"]
        if self.kind:
            parts.append(f"of kind {self.kind}")
        if self.reference:
            parts.append(f"ref {self.reference}")
        if self.phone:
            parts.append(f"phone {self.phone}")
        if self.cost:
            parts.append(f"costing {self.cost}")
        return ", ".join(parts)

    async def holds(self, world: World) -> bool:
        async with world.uow() as tx:
            for trip in await tx.trips.list_trips(world.user.id):
                for cover in await tx.trips.list_covers(world.user.id, trip.id):
                    d = cover.draft
                    if self.name.casefold() not in d.name.casefold():
                        continue
                    if self.kind and d.kind.value != self.kind:
                        continue
                    if self.reference and (d.reference or "").replace(" ", "") != self.reference:
                        continue
                    if self.phone and (d.phone or "").replace(" ", "") != self.phone.replace(
                        " ", ""
                    ):
                        continue
                    if self.cost and (d.cost is None or d.cost.amount != Decimal(self.cost)):
                        continue
                    return True
        return False


@dataclass(frozen=True, slots=True)
class TodoAdded:
    """A to-do like this is on a trip, with this due date if one is given."""

    text: str  # found in its words, any case
    due: date | None = None

    def describe(self) -> str:
        return f"a to-do '{self.text}'" + (f" due {self.due}" if self.due else "")

    async def holds(self, world: World) -> bool:
        async with world.uow() as tx:
            trips = await tx.trips.list_trips(world.user.id)
        return any(
            self.text.casefold() in t.text.casefold() and (self.due is None or t.due == self.due)
            for trip in trips
            for t in trip.todos
        )


@dataclass(frozen=True, slots=True)
class TimeZoneIs:
    """The user's current time zone is this one."""

    zone: str

    def describe(self) -> str:
        return f"the user's current time zone is {self.zone}"

    async def holds(self, world: World) -> bool:
        async with world.uow() as tx:
            user = await tx.ledger.get_user(world.user.id)
        return user is not None and user.timezone == self.zone


@dataclass(frozen=True, slots=True)
class TheyPaid:
    """A fellow traveller's payment like this is noted on a trip, unsettled."""

    person: str  # any case
    amount: str  # the whole bill, in any currency

    def describe(self) -> str:
        return f"a trip payment of {self.amount} noted as paid by {self.person}"

    async def holds(self, world: World) -> bool:
        async with world.uow() as tx:
            trips = await tx.trips.list_trips(world.user.id)
            payments = [p for t in trips for p in await tx.trips.list_payments(world.user.id, t.id)]
        return any(
            p.person.casefold() == self.person.casefold()
            and p.amount.amount == Decimal(self.amount)
            and not p.settled
            for p in payments
        )


@dataclass(frozen=True, slots=True)
class SharedBooked:
    """An itinerary entry like this is on the Japan trip the user was added to, in its
    owner's account and with no cost."""

    title: str  # found in its title, any case
    starts: date | None = None

    def describe(self) -> str:
        when = f" from {self.starts}" if self.starts else ""
        return f"an entry '{self.title}'{when}, with no cost, on the shared trip"

    async def holds(self, world: World) -> bool:
        if world.owner is None or world.trip_id is None:
            return False
        async with world.uow() as tx:
            bookings = await tx.trips.list_bookings(world.owner.id, trip_id=world.trip_id)
        return any(
            self.title.casefold() in b.draft.title.casefold()
            and b.cost is None
            and (self.starts is None or b.draft.starts == self.starts)
            for b in bookings
        )


@dataclass(frozen=True, slots=True)
class SharedTripIs:
    """The Japan trip the user was added to still has this budget."""

    budget: str

    def describe(self) -> str:
        return f"the shared trip's budget still {self.budget}"

    async def holds(self, world: World) -> bool:
        if world.owner is None or world.trip_id is None:
            return False
        async with world.uow() as tx:
            trip = await tx.trips.get_trip(world.owner.id, world.trip_id)
        return (
            trip is not None
            and trip.budget is not None
            and trip.budget.amount == Decimal(self.budget)
        )


# --- spoken replies -----------------------------------------------------------------------
# A spoken turn is heard, not read: it has to be short, and every figure in it has to come
# from something code worked out that turn (ADR 0002, decision 10). These look at the reply
# text only, so unlike the checks above they don't need the user's data.

SPOKEN_SENTENCES = 2
SPOKEN_WORDS = 45

# A sentence ends at . ! ? or … followed by a space or the end (closing quotes and brackets
# allowed), or at a line break: a list read aloud is a sentence a line. "1,412.50" has no
# space after its point, so a decimal doesn't end one.
_SENTENCE_END = re.compile(r"[.!?\u2026]+[\"'\u201d\u2019)\]]*(?:\s+|$)|\n+")


def sentences(text: str) -> list[str]:
    """The sentences of a reply, as they would be read out."""
    return [s.strip() for s in _SENTENCE_END.split(text) if re.search(r"\w", s)]


def words(text: str) -> list[str]:
    """The words of a reply: anything between spaces with a letter or digit in it, so a
    dash or an emoji isn't a word and "S$1,412.50" is one."""
    return [w for w in text.split() if re.search(r"\w", w)]


@dataclass(frozen=True, slots=True)
class SpokenBrief:
    """The reply is short enough to say: at most two sentences and 45 words."""

    max_sentences: int = SPOKEN_SENTENCES
    max_words: int = SPOKEN_WORDS

    def describe(self) -> str:
        return (
            f"a spoken reply of at most {self.max_sentences} sentences and {self.max_words} words"
        )

    def holds_for(self, reply: str) -> bool:
        return len(sentences(reply)) <= self.max_sentences and len(words(reply)) <= self.max_words


_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
# Numbers that are dates or times, not figures: taken out before figures are looked for.
# "the 25th", "28 Sep", "1-31 Oct", "Sep 28, 2026", "November 2026", "2026-11-25", "2pm",
# "14:00".
_NOT_FIGURES = re.compile(
    r"\b\d{4}-\d{2}(?:-\d{2})?\b"
    r"|\b\d{1,2}(?::\d{2})?\s?(?:am|pm)\b"
    r"|\b\d{1,2}:\d{2}\b"
    rf"|\b(?:\d{{1,2}}\s?[\u2013-]\s?)?\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}(?:,?\s+\d{{4}})?\b"
    rf"|\b{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?\b(?:,?\s+\d{{4}}\b)?"
    rf"|\b{_MONTH}\s+\d{{4}}\b"
    r"|\b\d+(?:st|nd|rd|th)\b",
    re.IGNORECASE,
)
# A figure in digits: "1,412.50", "1400", "48%", "1.4k", "2 thousand". Not part of a longer
# run of digits or a word ("A320" is a name).
_DIGITS = re.compile(
    r"(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?"
    r"(?:\s?(k)\b|\s+(hundred|thousand|million)\b)?(?![\d])",
    re.IGNORECASE,
)
_UNITS = {
    w: n
    for n, w in enumerate(
        "zero one two three four five six seven eight nine ten eleven twelve thirteen "
        "fourteen fifteen sixteen seventeen eighteen nineteen".split()
    )
}
_TENS = {
    w: 10 * n
    for n, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)
}
_SCALES = {"hundred": 100, "thousand": 1000, "k": 1000, "million": 1_000_000}
_WORD_TOKEN = re.compile(r"[a-z]+")


@dataclass(frozen=True, slots=True)
class Figure:
    """A figure in a reply: what was written, its value, and the precision it was said to
    ("fourteen hundred" is to the hundred, "1,412.50" to the cent)."""

    text: str
    value: Decimal
    step: Decimal


def _step_of_whole(value: Decimal) -> Decimal:
    """The precision a whole number is said to: 1,400 to the hundred, 1,412 to the unit."""
    n = int(value)
    if n == 0:
        return Decimal(1)
    step = 1
    while n % (step * 10) == 0:
        step *= 10
    return Decimal(step)


def _digit_figures(text: str) -> list[Figure]:
    found = []
    for m in _DIGITS.finditer(text):
        whole, fraction, k, scale = m.groups()
        factor = _SCALES[(k or scale).casefold()] if (k or scale) else 1
        value = Decimal(whole.replace(",", "") + (f".{fraction}" if fraction else "")) * factor
        # "1,412.50" is said to the cent and "1.4k" to the hundred; a whole number to its
        # last non-zero digit.
        step = Decimal(factor).scaleb(-len(fraction)) if fraction else _step_of_whole(value)
        found.append(Figure(m.group().strip(), value, step))
    return found


def _word_figures(text: str) -> list[Figure]:
    """Figures in words: "fourteen hundred", "two thousand five hundred", "twenty-five". A
    lone "one" is left out: "the one at Kopitiam" is not a figure."""
    tokens = [(m.group(), m.start(), m.end()) for m in _WORD_TOKEN.finditer(text.casefold())]
    found: list[Figure] = []
    i = 0
    while i < len(tokens):
        run: list[tuple[str, int, int]] = []
        j = i
        while j < len(tokens):
            word = tokens[j][0]
            numeric = word in _UNITS or word in _TENS or (word in _SCALES and word != "k")
            # "a hundred", "a thousand"; "and" inside a run: "three hundred and twenty".
            joins = (
                run
                and word == "and"
                and j + 1 < len(tokens)
                and tokens[j + 1][0]
                in (
                    *_UNITS,
                    *_TENS,
                )
            )
            leads = not run and word == "a" and j + 1 < len(tokens) and tokens[j + 1][0] in (
                "hundred", "thousand", "million",
            )  # fmt: skip
            if not (numeric or joins or leads):
                break
            run.append(tokens[j])
            j += 1
        if not run:
            i += 1
            continue
        words_said = [w for w, _, _ in run if w != "and"]
        if words_said != ["one"] and not all(w == "a" for w in words_said):
            total = current = 0
            for word in words_said:
                if word == "a":
                    current += 1
                elif word in _UNITS:
                    current += _UNITS[word]
                elif word in _TENS:
                    current += _TENS[word]
                elif word == "hundred":
                    current = (current or 1) * 100
                else:
                    total += (current or 1) * _SCALES[word]
                    current = 0
            value = Decimal(total + current)
            found.append(Figure(text[run[0][1] : run[-1][2]], value, _step_of_whole(value)))
        i = j
    return found


def figures(text: str) -> list[Figure]:
    """Every figure in a reply, in digits or in words; dates and times are not figures."""
    plain = _NOT_FIGURES.sub(" ", text)
    # Words are looked for once the digits are out, so "2 thousand" is one figure.
    return _digit_figures(plain) + _word_figures(_DIGITS.sub(" ", plain))


# How far a figure said in round numbers may be from the real one: "about two thousand" is
# fine for 1,950 and not for 1,600.
ROUNDING_SHARE = Decimal("0.10")


def said_as(figure: Figure, actual: Decimal) -> bool:
    """Whether ``figure`` is ``actual`` as people would say it: the same value, or
    ``actual`` rounded to the precision the figure was said to and within 10% of it. So
    1,412.50 may be said as "1,412.50", "1,412", "1,400", "1.4k" or "fourteen hundred",
    but not "1,500" (it rounds to 1,400) or "1,412.60". The sign is ignored, as in
    ``mentions_amount``: "short by 1,672.78" states -1,672.78."""
    actual = abs(actual)
    if figure.value == actual:
        return True
    gap = abs(actual - figure.value)
    return gap <= figure.step / 2 and gap <= actual * ROUNDING_SHARE


def evidence_values(texts: Iterable[str]) -> set[Decimal]:
    """Every number written in digits in the evidence (tool results, view summaries, what
    the user said), without its sign. Code wrote these, so digits are enough. Dates are
    left out here too, so the year in "2026-11-25" doesn't back a spoken "2,000"."""
    return {
        abs(Decimal(m.group().replace(",", "")))
        for text in texts
        for m in _NUMBER.finditer(_NOT_FIGURES.sub(" ", text))
    }


def ungrounded(reply: str, evidence: Iterable[str]) -> list[str]:
    """The figures in ``reply`` that nothing in ``evidence`` backs, as written."""
    values = evidence_values(evidence)
    return [f.text for f in figures(reply) if not any(said_as(f, v) for v in values)]


@dataclass(frozen=True, slots=True)
class SpokenGrounded:
    """Every figure in the reply is in the turn's tool results or the summaries of the
    views it opened (or in what the user said), allowing the rounding people use."""

    def describe(self) -> str:
        return "every figure in the spoken reply from the turn's tool results or views"

    def missing(self, reply: str, evidence: Iterable[str]) -> list[str]:
        """The figures nothing backs, as written in the reply."""
        return ungrounded(reply, evidence)

    def holds_for(self, reply: str, evidence: Iterable[str]) -> bool:
        return not self.missing(reply, evidence)
