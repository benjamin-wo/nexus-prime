"""Trips: a trip is a money object first. Its dates, budget, money set aside for it
and what was spent on it. Pure rules, no I/O.

Travel never books or buys anything. A trip is made by hand ("Tokyo 10-20 Jan,
budget S$3,000") or, later, from research.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from decimal import ROUND_CEILING, Decimal
from enum import StrEnum
from itertools import pairwise
from uuid import UUID

from nexus.domain.destination_photos import place_key
from nexus.domain.errors import InvalidInput
from nexus.domain.ledger import UserId, clean_name, require_positive
from nexus.domain.money import Money
from nexus.domain.packing import PackItem
from nexus.domain.prep import Todo
from nexus.domain.private import hide_private as hide_private  # also imported from here

MAX_TRIPS = 50
MAX_TRIP_DAYS = 120
MAX_COMPANIONS = 12
MAX_PLANNED = 12
# How many of the biggest categories the spending section shows.
TOP_CATEGORIES = 5


class TripStatus(StrEnum):
    UPCOMING = "upcoming"
    ONGOING = "ongoing"
    FINISHED = "finished"


class GettingAround(StrEnum):
    """How a trip gets about beyond walking distance."""

    TRANSIT = "transit"  # public transport, driving only where there's none
    CAR = "car"  # a hire car


# The ways picked for a trip's hops ("<from entry>:<to entry>" to walk, transit or
# drive), newest last; the oldest are let go past this many.
MAX_HOP_MODES = 200


@dataclass(frozen=True, slots=True)
class Stop:
    """Where the trip is for a stretch of days: a city or area, from its first day to
    its last. One stop's last day may be the next one's first (the travel day).

    ``lat``/``lon`` are where the stop is, from Wikipedia (Wikidata, CC0; never Google's
    places, whose terms forbid keeping coordinates), found in the background after the
    stops are saved (application/stop_places.py). ``looked`` is the day Wikipedia was last
    asked and had nothing (or couldn't answer), so a name isn't asked again every sweep;
    ``failed`` counts the times in a row it couldn't answer, which lengthens the wait."""

    name: str
    start: date
    end: date
    lat: float | None = None
    lon: float | None = None
    looked: date | None = None
    failed: int = 0

    @property
    def nights(self) -> int:
        return (self.end - self.start).days


@dataclass(frozen=True, slots=True)
class DayWatch:
    """Private plan in the local wall time shown on the itinerary."""

    day: date
    city: str | None = None
    start: time | None = None
    end: time | None = None


@dataclass(frozen=True, slots=True)
class RateWatch:
    """Owner-only. Price this exact amount in the home currency through the trip's end."""

    amount: Money
    ceiling: Money


@dataclass(frozen=True, slots=True)
class Trip:
    id: UUID
    user_id: UserId
    destination: str
    start: date
    end: date
    currency: str  # what's spent there: expenses in it between the dates are the trip's
    # In the home currency, like the set-aside and the planned amounts.
    budget: Money | None
    companions: tuple[str, ...]
    set_aside: Money | None  # each payday until the trip
    planned: dict[str, Money]  # by category name
    created_at: datetime
    updated_at: datetime
    notes: str | None = None  # the user's own: what to pack, who to meet
    # A label per day of the trip, such as the city ("Busan") or the plan ("Day trip").
    day_labels: dict[date, str] = field(default_factory=dict)
    photo_id: UUID | None = None  # its header photo, once found (destination_photos.py)
    photo_off: bool = False  # the user chose to show no photo
    packing: tuple[PackItem, ...] = ()
    getting_around: GettingAround = GettingAround.TRANSIT
    hop_modes: dict[str, str] = field(default_factory=dict)  # see MAX_HOP_MODES
    # The stops the user set, in order. Empty: they follow the hotels (suggest_stops).
    stops: tuple[Stop, ...] = ()
    # Whether its costs are split evenly with the travellers (once there are any), and
    # the expenses the user marked "just mine" so they aren't offered again.
    split_evenly: bool = True
    not_split: tuple[UUID, ...] = ()
    # The Prep tab: to-dos, and the suggestions the user said aren't needed (see prep.py).
    todos: tuple[Todo, ...] = ()
    prep_dismissed: tuple[str, ...] = ()
    rate_watch: RateWatch | None = None
    day_watch: DayWatch | None = None

    def with_itinerary(self, trip: "Trip", home: str) -> "Trip":
        """Keep settings outside the edit form, including a watch if its currencies still match."""
        return replace(
            trip,
            photo_off=self.photo_off,
            packing=self.packing,
            getting_around=self.getting_around,
            hop_modes=self.hop_modes,
            split_evenly=self.split_evenly,
            not_split=self.not_split,
            todos=self.todos,
            prep_dismissed=self.prep_dismissed,
            day_watch=self.day_watch
            if self.day_watch and trip.start <= self.day_watch.day <= trip.end
            else None,
            rate_watch=self.rate_watch
            if self.currency == trip.currency
            and self.rate_watch
            and self.rate_watch.ceiling.currency == home
            else None,
        )

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def status(self, today: date) -> TripStatus:
        if today < self.start:
            return TripStatus.UPCOMING
        if today <= self.end:
            return TripStatus.ONGOING
        return TripStatus.FINISHED

    def day_number(self, today: date) -> int | None:
        """Day 3 of 10, while it's on."""
        if self.status(today) is not TripStatus.ONGOING:
            return None
        return (today - self.start).days + 1


@dataclass(frozen=True, slots=True)
class Share:
    """A trip's read-only link: the token is the whole permission."""

    token: str
    # Whether it shows flights, stays and tickets. Money, references, notes and who's
    # going are never shown.
    show_bookings: bool = True


def clean_destination(raw: str) -> str:
    return clean_name(raw, field_name="destination")


MAX_NOTES = 2000


def clean_notes(raw: str | None) -> str | None:
    """Free notes, kept as written (line breaks too) but without card or passport
    numbers."""
    if raw is None:
        return None
    text = "\n".join(line.rstrip() for line in raw.strip().splitlines())[:MAX_NOTES]
    return hide_private(text) or None


MAX_DAY_LABEL = 40


def clean_day_label(trip: Trip, day: date, raw: str | None) -> dict[date, str]:
    """The trip's day labels with ``day``'s set (or cleared when blank)."""
    if not trip.start <= day <= trip.end:
        raise InvalidInput(f"{day:%d %b} isn't one of the trip's days")
    labels = dict(trip.day_labels)
    text = " ".join((raw or "").split())[:MAX_DAY_LABEL]
    if text:
        labels[day] = text
    else:
        labels.pop(day, None)
    return labels


MAX_STOPS = 10
MAX_STOP_NAME = 40


def clean_stop_name(raw: str) -> str:
    """A stop's name on one line, 1 to MAX_STOP_NAME characters."""
    text = " ".join(raw.split())
    if not text:
        raise InvalidInput("a stop needs a name")
    if len(text) > MAX_STOP_NAME:
        raise InvalidInput(f"a stop's name can be at most {MAX_STOP_NAME} characters")
    return text


def keep_places(stops: Sequence[Stop], known: Iterable[Stop]) -> tuple[Stop, ...]:
    """``stops`` with the coordinates (and "looked" days) of the ``known`` stops of the same
    name, so changing a stop's days or re-saving the list doesn't lose where it is. A stop
    that already has its own coordinates keeps them."""
    by_name = {place_key(k.name): k for k in known if place_key(k.name)}
    out: list[Stop] = []
    for s in stops:
        old = by_name.get(place_key(s.name))
        if old is None or (s.lat is not None and s.lon is not None):
            out.append(s)
        elif old.lat is not None and old.lon is not None:
            out.append(Stop(s.name, s.start, s.end, old.lat, old.lon))
        else:
            same = s.looked is None and s.failed == 0
            out.append(
                Stop(
                    s.name,
                    s.start,
                    s.end,
                    looked=old.looked if same else s.looked,
                    failed=old.failed if same else s.failed,
                )
            )
    return tuple(out)


def clean_stops(trip: Trip, raw: Iterable[Stop], known: Iterable[Stop] = ()) -> tuple[Stop, ...]:
    """The trip's stops from what was given: named, inside the trip, in date order and
    not overlapping (one stop may end the day the next begins). Nothing at all means
    "follow the hotels" again. A stop named like one of the ``known`` ones is where
    that one is."""
    found = sorted(
        (
            Stop(clean_stop_name(s.name), s.start, s.end, s.lat, s.lon, s.looked, s.failed)
            for s in raw
        ),
        key=lambda s: (s.start, s.end),
    )
    if len(found) > MAX_STOPS:
        raise InvalidInput(f"at most {MAX_STOPS} stops on a trip")
    for stop in found:
        if stop.end < stop.start:
            raise InvalidInput(f"{stop.name} ends before it starts")
        if stop.start < trip.start or stop.end > trip.end:
            raise InvalidInput(f"{stop.name} is outside the trip's dates")
    for before, after in pairwise(found):
        if after.start < before.end or after.start == before.start:
            raise InvalidInput(f"{before.name} and {after.name} overlap")
    return keep_places(found, known)


def clean_currency(raw: str) -> str:
    code = raw.strip().upper()
    if len(code) != 3 or not code.isalpha() or not code.isascii():
        raise InvalidInput(f"{raw!r} isn't a currency code like JPY")
    return code


def check_dates(start: date, end: date) -> None:
    if end < start:
        raise InvalidInput("the trip ends before it starts")
    if (end - start).days + 1 > MAX_TRIP_DAYS:
        raise InvalidInput(f"a trip can be at most {MAX_TRIP_DAYS} days")


def clean_companions(names: Iterable[str]) -> tuple[str, ...]:
    found: list[str] = []
    for raw in names:
        name = clean_name(raw, field_name="companion")
        if name.casefold() not in {n.casefold() for n in found}:
            found.append(name)
    if len(found) > MAX_COMPANIONS:
        raise InvalidInput(f"at most {MAX_COMPANIONS} people on a trip")
    return tuple(found)


def home_amount(amount: Money | None, home: str, *, what: str) -> Money | None:
    if amount is None:
        return None
    if amount.currency != home:
        raise InvalidInput(f"the {what} is kept in your home currency, {home}")
    return require_positive(amount)


def clean_planned(planned: dict[str, Money], home: str) -> dict[str, Money]:
    found: dict[str, Money] = {}
    for raw, amount in planned.items():
        name = clean_name(raw, field_name="category")
        key = next((k for k in found if k.casefold() == name.casefold()), name)
        if amount.currency != home:
            raise InvalidInput(f"planned amounts are kept in your home currency, {home}")
        checked = require_positive(amount)
        found[key] = found[key] + checked if key in found else checked
    if len(found) > MAX_PLANNED:
        raise InvalidInput(f"plan at most {MAX_PLANNED} categories")
    return found


# --- spending --------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TripItem:
    """One expense on the trip: the user's own share (the bill less what others'
    shares of it are), and that in the home currency at the day's rate."""

    transaction_id: UUID
    day: date  # local
    counterparty: str | None
    category: str | None
    amount: Money
    home: Money | None  # None when there's no rate for that day
    linked: bool  # added to the trip by hand rather than by its dates and currency


@dataclass(frozen=True, slots=True)
class CategorySpend:
    name: str
    planned: Money | None
    spent: Money


@dataclass(frozen=True, slots=True)
class TripSpending:
    spent: Money
    left: Money | None  # the budget less what's spent; below zero when over
    percent: int | None  # of the budget
    before: Money  # spent before the trip began: flights, hotel deposits
    today: Money | None  # while it's on
    per_day: Money | None  # the average over the days so far
    per_day_left: Money | None  # what's left over the days still to go, today included
    categories: list[CategorySpend]  # biggest first, planned ones included
    unconverted: int  # expenses with no rate for their day, left out of the totals


def _divide(amount: Money, parts: int) -> Money:
    return Money((amount.amount / parts).quantize(Decimal("0.01")), amount.currency)


def spending(trip: Trip, items: Sequence[TripItem], today: date, home: str) -> TripSpending:
    zero = Money.zero(home)
    counted = [i for i in items if i.home is not None]
    spent = sum((i.home for i in counted if i.home), zero)
    before = sum((i.home for i in counted if i.home and i.day < trip.start), zero)
    status = trip.status(today)

    left = percent = None
    if trip.budget is not None:
        left = trip.budget - spent
        percent = int(spent.amount * 100 / trip.budget.amount)

    today_spent = per_day = per_day_left = None
    if status is not TripStatus.UPCOMING:
        last = min(today, trip.end)
        elapsed = (last - trip.start).days + 1
        during = sum((i.home for i in counted if i.home and trip.start <= i.day <= last), zero)
        per_day = _divide(during, elapsed)
    if status is TripStatus.ONGOING:
        today_spent = sum((i.home for i in counted if i.home and i.day == today), zero)
        if left is not None:
            remaining = (trip.end - today).days + 1
            per_day_left = _divide(left, remaining) if left.is_positive else zero

    by_name: dict[str, Money] = {}
    for i in counted:
        if i.home is not None:
            name = i.category or "Uncategorised"
            by_name[name] = by_name.get(name, zero) + i.home
    planned = {k.casefold(): (k, v) for k, v in trip.planned.items()}
    categories = [
        CategorySpend(name, planned.pop(name.casefold(), (name, None))[1], amount)
        for name, amount in sorted(by_name.items(), key=lambda kv: (-kv[1].amount, kv[0]))
    ]
    categories += [CategorySpend(name, amount, zero) for name, amount in planned.values()]
    return TripSpending(
        spent=spent,
        left=left,
        percent=percent,
        before=before,
        today=today_spent,
        per_day=per_day,
        per_day_left=per_day_left,
        categories=categories,
        unconverted=len(items) - len(counted),
    )


# --- setting money aside -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SetAside:
    per_payday: Money | None
    paydays_done: int  # since the trip was made, today included
    paydays_left: int  # from tomorrow until the day before the trip
    saved: Money | None  # what should be put aside by now, at the planned amount
    by_start: Money | None  # and by the day before the trip
    covers_budget: bool | None
    # What each payday left would need to be to reach the budget. None without a
    # budget or with no paydays left.
    suggested: Money | None
    fits: bool | None = None  # whether the forecast to the trip stays above zero
    next_payday: date | None = field(default=None)


def set_aside(trip: Trip, done: Sequence[date], ahead: Sequence[date], home: str) -> SetAside:
    """``done``: paydays from the day the trip was made to today; ``ahead``: paydays
    after today and before the trip starts."""
    per = trip.set_aside
    saved = by_start = None
    if per is not None:
        saved = Money(per.amount * len(done), home)
        by_start = Money(per.amount * (len(done) + len(ahead)), home)
    covers = suggested = None
    if trip.budget is not None:
        if by_start is not None:
            covers = by_start >= trip.budget
        if ahead:
            short = trip.budget - (saved or Money.zero(home))
            if short.is_positive:
                each = (short.amount / len(ahead)).quantize(Decimal(1), rounding=ROUND_CEILING)
                suggested = Money(each, home)
    return SetAside(
        per_payday=per,
        paydays_done=len(done),
        paydays_left=len(ahead),
        saved=saved,
        by_start=by_start,
        covers_budget=covers,
        suggested=suggested,
        next_payday=ahead[0] if ahead else None,
    )


# --- settling up -----------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Owed:
    """What one companion still owes the user for the trip."""

    name: str
    amounts: list[Money]  # one per currency
    home: Money | None  # in the home currency; None if a rate is missing


def describe_trip(trip: Trip, today: date) -> str:
    status = trip.status(today)
    when = f"{trip.start:%d %b} to {trip.end:%d %b %Y} ({trip.days} days)"
    parts = [f"{trip.destination}, {when}, spending in {trip.currency}"]
    if status is TripStatus.UPCOMING:
        parts.append(f"in {(trip.start - today).days} days")
    elif status is TripStatus.ONGOING:
        parts.append(f"day {trip.day_number(today)} of {trip.days}")
    else:
        parts.append("finished")
    if trip.budget:
        parts.append(f"budget {trip.budget}")
    if trip.companions:
        parts.append("with " + ", ".join(trip.companions))
    if trip.set_aside:
        parts.append(f"setting aside {trip.set_aside} each payday")
    text = "; ".join(parts)
    if trip.notes:
        text += f". Notes: {' / '.join(trip.notes.splitlines())}"
    return text


# --- getting ready ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Stay:
    """A hotel stay, for checking which nights have somewhere to sleep."""

    check_in: date
    check_out: date | None


@dataclass(frozen=True, slots=True)
class Readiness:
    """What a trip still needs: nights without a place to stay, a way there."""

    nights_without_stay: list[date]  # each night (the evening's date) not covered
    has_transport: bool  # a flight or train is on the itinerary
    has_budget: bool

    @property
    def done(self) -> int:
        return sum((not self.nights_without_stay, self.has_transport, self.has_budget))

    TOTAL = 3


def readiness(trip: Trip, stays: Sequence[Stay], has_transport: bool) -> Readiness:
    nights = [trip.start + timedelta(days=n) for n in range(trip.days - 1)]
    covered: set[date] = set()
    for s in stays:
        last = s.check_out or s.check_in + timedelta(days=1)
        day = s.check_in
        while day < last:
            covered.add(day)
            day += timedelta(days=1)
    return Readiness(
        [n for n in nights if n not in covered], has_transport, trip.budget is not None
    )
