"""Trips (Travel department): making them, what's been spent on them, money set
aside for them and who still owes what afterwards.

Spending on a trip is found, not filed: money out in the trip's currency on one of
its days counts, as does anything added to it by hand, less anything taken off by
hand. The user's own share counts (a bill less the shares of it others owe), in the
home currency at the rate for the day it was spent.
"""

import asyncio
import re
import secrets
from collections.abc import Callable, Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from enum import StrEnum
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from nexus.application import cashflow, fx, stop_places
from nexus.application.destination_photos import queue_photo
from nexus.application.fx import RateSource
from nexus.application.ports import UnitOfWork
from nexus.domain.bookings import EARLY_DAYS, Booking, BookingKind
from nexus.domain.destination_photos import first_place, place_key, season
from nexus.domain.errors import InvalidInput, NotFound
from nexus.domain.ledger import Direction, User, UserId, same_person
from nexus.domain.money import Money
from nexus.domain.packing import Outlook, PackItem, clean_list, suggestions
from nexus.domain.planning import SalarySchedule, paydays
from nexus.domain.prep import Cover
from nexus.domain.private import hide_private
from nexus.domain.settle import (
    Debt,
    DebtKind,
    PaidByOther,
    PersonBalance,
    describe_balance,
    settle_up,
)
from nexus.domain.stops import suggest_stops
from nexus.domain.trips import (
    MAX_TRIPS,
    GettingAround,
    Owed,
    Readiness,
    SetAside,
    Share,
    Stay,
    Stop,
    Trip,
    TripItem,
    TripSpending,
    TripStatus,
    check_dates,
    clean_companions,
    clean_currency,
    clean_day_label,
    clean_destination,
    clean_notes,
    clean_planned,
    clean_stops,
    describe_trip,
    home_amount,
    readiness,
    set_aside,
    spending,
)

type UowFactory = Callable[[], UnitOfWork]

MAX_EXPENSES = 1000
# A finished trip still worth a settle-up reminder on Home.
SETTLE_DAYS = 45


@dataclass(frozen=True, slots=True)
class TripDraft:
    destination: str
    start: date
    end: date
    currency: str
    budget: Money | None = None
    companions: list[str] = field(default_factory=list)
    set_aside: Money | None = None
    planned: dict[str, Money] = field(default_factory=dict)
    notes: str | None = None


def local_today(user: User, now: datetime) -> date:
    return now.astimezone(ZoneInfo(user.timezone)).date()


def _build(
    user: User,
    draft: TripDraft,
    trip_id: UUID,
    created: datetime,
    now: datetime,
    day_labels: dict[date, str] | None = None,
) -> Trip:
    check_dates(draft.start, draft.end)
    home = user.home_currency
    return Trip(
        id=trip_id,
        user_id=user.id,
        destination=clean_destination(draft.destination),
        start=draft.start,
        end=draft.end,
        currency=clean_currency(draft.currency),
        budget=home_amount(draft.budget, home, what="budget"),
        companions=clean_companions(draft.companions),
        set_aside=home_amount(draft.set_aside, home, what="amount to set aside"),
        planned=clean_planned(draft.planned, home),
        created_at=created,
        updated_at=now,
        notes=clean_notes(draft.notes),
        # Labels on days the trip no longer has are dropped.
        day_labels={d: v for d, v in (day_labels or {}).items() if draft.start <= d <= draft.end},
    )


async def create_trip(uow: UnitOfWork, user: User, draft: TripDraft, *, now: datetime) -> Trip:
    trip = _build(user, draft, uuid4(), now, now)
    async with uow:
        if len(await uow.trips.list_trips(user.id)) >= MAX_TRIPS:
            raise InvalidInput(f"keep at most {MAX_TRIPS} trips; delete an old one first")
        await uow.trips.insert_trip(trip, user.home_currency)
        await queue_photo(uow, now)
        # Bookings already read (from email or a screenshot) for these dates join it.
        for booking in await uow.trips.list_bookings(user.id, unattached=True):
            if (
                booking.scheduled
                and trip.start - timedelta(days=EARLY_DAYS) <= booking.starts <= trip.end
            ):
                await uow.trips.set_booking(
                    user.id, booking.id, trip_id=trip.id, transaction_id=booking.transaction_id
                )
                if booking.transaction_id is not None:
                    await uow.trips.set_link(
                        user.id, trip.id, booking.transaction_id, included=True, at=now
                    )
        await uow.commit()
    return trip


async def update_trip(
    uow: UnitOfWork, user: User, trip_id: UUID, draft: TripDraft, *, now: datetime
) -> Trip:
    async with uow:
        current = await uow.trips.get_trip(user.id, trip_id)
        if current is None:
            raise NotFound("no trip with that id")
        trip = _build(user, draft, trip_id, current.created_at, now, current.day_labels)
        trip = replace(
            trip,
            photo_off=current.photo_off,
            packing=current.packing,
            getting_around=current.getting_around,
            hop_modes=current.hop_modes,
            split_evenly=current.split_evenly,
            not_split=current.not_split,
            todos=current.todos,
            prep_dismissed=current.prep_dismissed,
            rate_watch=current.rate_watch
            if current.currency == trip.currency
            and current.rate_watch
            and current.rate_watch.ceiling.currency == user.home_currency
            else None,
        )
        with suppress(InvalidInput):  # else the new dates leave them out: back to the hotels'
            trip = replace(trip, stops=clean_stops(trip, current.stops))
        await uow.trips.update_trip(trip, user.home_currency)
        if (trip.destination, trip.start) != (current.destination, current.start):
            # Somewhere or some season else: a new header photo.
            await uow.trips.clear_trip_photo(user.id, trip_id)
            await queue_photo(uow, now)
        else:
            trip = replace(trip, photo_id=current.photo_id)
        await uow.commit()
    return trip


async def set_day_label(
    uow: UnitOfWork, user: User, trip_id: UUID, day: date, label: str | None, *, now: datetime
) -> Trip:
    """Names a day of the trip ("Busan", "Day trip to Nikko"); blank clears it."""
    async with uow:
        current = await uow.trips.get_trip(user.id, trip_id)
        if current is None:
            raise NotFound("no trip with that id")
        trip = replace(current, day_labels=clean_day_label(current, day, label), updated_at=now)
        await uow.trips.update_trip(trip, user.home_currency)
        await uow.commit()
    return trip


async def set_stops(
    uow: UnitOfWork, user: User, trip_id: UUID, stops: Iterable[Stop], *, now: datetime
) -> Trip:
    """Sets the trip's stops (cities or areas, by dates); none at all goes back to
    following the hotels."""
    async with uow:
        current = await uow.trips.get_trip(user.id, trip_id)
        if current is None:
            raise NotFound("no trip with that id")
        trip = replace(current, stops=clean_stops(current, stops, current.stops), updated_at=now)
        await uow.trips.update_trip(trip, user.home_currency)
        await stop_places.queue_stop_places(uow, now, trip.stops)
        await uow.commit()
    return trip


async def set_getting_around(
    uow: UnitOfWork, user: User, trip_id: UUID, by: GettingAround, *, now: datetime
) -> Trip:
    """Public transport or a hire car: how longer hops go unless one was picked."""
    async with uow:
        current = await uow.trips.get_trip(user.id, trip_id)
        if current is None:
            raise NotFound("no trip with that id")
        trip = replace(current, getting_around=by, updated_at=now)
        await uow.trips.update_trip(trip, user.home_currency)
        await uow.commit()
    return trip


async def set_notes(
    uow: UnitOfWork, user: User, trip_id: UUID, notes: str | None, *, now: datetime
) -> Trip:
    """Replaces the trip's notes (blank clears them). Nothing else about the trip changes."""
    async with uow:
        current = await uow.trips.get_trip(user.id, trip_id)
        if current is None:
            raise NotFound("no trip with that id")
        trip = replace(current, notes=clean_notes(notes), updated_at=now)
        await uow.trips.update_trip(trip, user.home_currency)
        await uow.commit()
    return trip


def draft_of(trip: Trip) -> TripDraft:
    return TripDraft(
        trip.destination,
        trip.start,
        trip.end,
        trip.currency,
        trip.budget,
        list(trip.companions),
        trip.set_aside,
        dict(trip.planned),
        trip.notes,
    )


async def delete_trip(uow: UnitOfWork, user_id: UserId, trip_id: UUID) -> None:
    async with uow:
        if not await uow.trips.delete_trip(user_id, trip_id):
            raise NotFound("no trip with that id")
        await uow.commit()


async def list_trips(uow: UnitOfWork, user_id: UserId) -> list[Trip]:
    async with uow:
        return await uow.trips.list_trips(user_id)


async def get_trip(uow: UnitOfWork, user_id: UserId, trip_id: UUID) -> Trip:
    async with uow:
        trip = await uow.trips.get_trip(user_id, trip_id)
    if trip is None:
        raise NotFound("no trip with that id")
    return trip


# --- the read-only link for the people going -------------------------------------------

# Long enough that a link can't be guessed; the token is the whole permission.
SHARE_TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,64}$")


async def share_link(uow: UnitOfWork, user_id: UserId, trip_id: UUID) -> Share | None:
    """The trip's link, if it's shared."""
    async with uow:
        if await uow.trips.get_trip(user_id, trip_id) is None:
            raise NotFound("no trip with that id")
        return await uow.trips.get_share(user_id, trip_id)


async def share_trip(
    uow: UnitOfWork,
    user_id: UserId,
    trip_id: UUID,
    *,
    renew: bool,
    show_bookings: bool | None = None,
    now: datetime,
) -> Share:
    """The trip's link, made if it has none. ``renew`` replaces it with a new one, so
    the old link stops working. ``show_bookings`` sets whether the link shows flights,
    stays and tickets (on for a new link); left out, the link keeps what it had."""
    async with uow:
        if await uow.trips.get_trip(user_id, trip_id) is None:
            raise NotFound("no trip with that id")
        current = await uow.trips.get_share(user_id, trip_id)
        if current is None or renew:
            kept = current.show_bookings if current else True
            show = kept if show_bookings is None else show_bookings
            share = Share(secrets.token_urlsafe(32), show)
            await uow.trips.set_share(user_id, trip_id, share, now)
            await uow.commit()
            return share
        if show_bookings is not None and show_bookings != current.show_bookings:
            await uow.trips.set_show_bookings(user_id, trip_id, show_bookings)
            await uow.commit()
            return Share(current.token, show_bookings)
        return current


async def stop_sharing(uow: UnitOfWork, user_id: UserId, trip_id: UUID) -> None:
    """The link stops working. Nothing to do when the trip isn't shared."""
    async with uow:
        if await uow.trips.get_trip(user_id, trip_id) is None:
            raise NotFound("no trip with that id")
        await uow.trips.remove_share(user_id, trip_id)
        await uow.commit()


@dataclass(frozen=True, slots=True)
class SharedTrip:
    trip: Trip
    bookings: list[Booking]  # what the link shows
    show_bookings: bool
    # Days a hidden booking starts or ends on (dates only), so the page can say
    # "Travel day" rather than "Free day".
    hidden_days: list[date]


async def open_shared(uow: UnitOfWork, token: str) -> SharedTrip:
    """The trip a link opens and the bookings it shows (none of the flights, stays and
    tickets when the owner turned them off). NotFound for a malformed, unknown or
    stopped link, all alike, so a link can't be probed."""
    if not SHARE_TOKEN.match(token):
        raise NotFound("this link doesn't open a trip")
    async with uow:
        found = await uow.trips.shared_trip(token)
        if found is None:
            raise NotFound("this link doesn't open a trip")
        trip, share = found
        bookings = await uow.trips.list_bookings(trip.user_id, trip_id=trip.id)
    if share.show_bookings:
        return SharedTrip(trip, bookings, True, [])
    hidden = [b for b in bookings if b.scheduled and b.is_booking]
    days = {d for b in hidden for d in (b.draft.starts, b.draft.ends) if d is not None}
    return SharedTrip(trip, [b for b in bookings if not b.is_booking], False, sorted(days))


def current_or_next(trips: list[Trip], today: date) -> Trip | None:
    """The trip that's on, else the next one, else the one that ended last."""
    ongoing = [t for t in trips if t.status(today) is TripStatus.ONGOING]
    if ongoing:
        return min(ongoing, key=lambda t: t.start)
    upcoming = [t for t in trips if t.status(today) is TripStatus.UPCOMING]
    if upcoming:
        return min(upcoming, key=lambda t: t.start)
    return max(trips, key=lambda t: t.end) if trips else None


def named(trips: Iterable[Trip], name: str) -> list[Trip]:
    """The trips whose destination ``name`` is part of ("Japan" finds "Tokyo, Japan")."""
    wanted = name.strip().casefold()
    return [
        t for t in trips if wanted in t.destination.casefold() or same_person(t.destination, name)
    ]


async def find_trip(uow: UnitOfWork, user: User, name: str | None, *, now: datetime) -> Trip:
    """A trip by its destination ("Japan" finds "Tokyo, Japan"); with no name, the
    one that's on or next."""
    trips = await list_trips(uow, user.id)
    if not trips:
        raise NotFound("no trips yet")
    today = local_today(user, now)
    if not name or not name.strip():
        found = current_or_next(trips, today)
        if found is None:
            raise NotFound("no trips yet")
        return found
    matches = named(trips, name)
    if not matches:
        raise NotFound(
            f"no trip to {name.strip()}; trips: " + ", ".join(t.destination for t in trips)
        )
    return current_or_next(matches, today) or matches[0]


async def _expense(uow: UnitOfWork, user_id: UserId, trip_id: UUID, transaction_id: UUID) -> None:
    if await uow.trips.get_trip(user_id, trip_id) is None:
        raise NotFound("no trip with that id")
    tx = await uow.ledger.get_transaction(user_id, transaction_id)
    if tx is None:
        raise NotFound("no transaction with that id")
    if tx.direction is not Direction.OUT:
        raise InvalidInput("only money out can be trip spending")


async def add_expense(
    uow: UnitOfWork, user_id: UserId, trip_id: UUID, transaction_id: UUID, *, now: datetime
) -> None:
    async with uow:
        await _expense(uow, user_id, trip_id, transaction_id)
        await uow.trips.set_link(user_id, trip_id, transaction_id, included=True, at=now)
        await uow.commit()


async def remove_expense(
    uow: UnitOfWork, user_id: UserId, trip_id: UUID, transaction_id: UUID, *, now: datetime
) -> None:
    """Takes it off the trip, and keeps it off even if its date and currency match."""
    async with uow:
        await _expense(uow, user_id, trip_id, transaction_id)
        await uow.trips.set_link(user_id, trip_id, transaction_id, included=False, at=now)
        await uow.commit()


# --- the trip page ---------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TripView:
    trip: Trip
    today: date
    status: TripStatus
    items: list[TripItem]
    spending: TripSpending
    saving: SetAside
    paid: bool  # whether the user has a pay schedule, which set-aside needs
    owed: list[Owed]
    # Bookings on the trip (its itinerary), and their cost in the home currency.
    bookings: list[Booking] = field(default_factory=list)
    booked: Money | None = None
    # Booked but not logged yet, so not in what's spent. Covers (insurance, a visa) with
    # a cost count here exactly as bookings do.
    booked_unlogged: Money | None = None
    # The budget less what's spent and what's booked but not logged.
    to_spend: Money | None = None
    ready: Readiness = field(default_factory=lambda: Readiness([], False, False))
    # Costs not split yet while the trip splits evenly (newest first), and the ones
    # the user marked "just mine".
    to_split: list[TripItem] = field(default_factory=list)
    just_mine: list[UUID] = field(default_factory=list)
    # What fellow travellers paid that the user shares in, and where the user stands
    # with each person (what they owe less what's owed them), in the home currency.
    paid_by_others: list[PaidByOther] = field(default_factory=list)
    balances: list[PersonBalance] = field(default_factory=list)
    # Cover and documents on the Prep tab, oldest first, with their costs.
    covers: list[Cover] = field(default_factory=list)

    @property
    def days_until(self) -> int:
        return (self.trip.start - self.today).days


@dataclass(frozen=True, slots=True)
class Spent:
    items: list[TripItem]
    ids: set[UUID]  # every expense on the trip
    unsplit: set[UUID]  # of those, the ones nobody owes a share of
    labels: dict[UUID, str | None]  # who each was paid to


async def spent_on(uow: UowFactory, rates: RateSource, user: User, trip: Trip) -> Spent:
    async with uow() as tx:
        expenses = await tx.trips.trip_expenses(user.id, trip, user.timezone, limit=MAX_EXPENSES)
    home = user.home_currency
    own = [(e, e.transaction.amount - e.others) for e in expenses]
    found = await fx.rates_for(rates, home, ((m.currency, e.day) for e, m in own))
    items = [
        TripItem(
            transaction_id=e.transaction.id,
            day=e.day,
            counterparty=e.transaction.counterparty,
            category=e.category,
            amount=amount,
            home=fx.convert(amount, e.day, home, found).home,
            linked=e.linked,
        )
        for e, amount in own
        if amount.is_positive
    ]
    return Spent(
        items,
        {e.transaction.id for e in expenses},
        {e.transaction.id for e in expenses if e.others.is_zero},
        {e.transaction.id: e.transaction.counterparty for e in expenses},
    )


async def _owed(
    uow: UowFactory, rates: RateSource, user: User, ids: set[UUID], today: date
) -> list[Owed]:
    async with uow() as tx:
        ious = [i for i in await tx.ledger.open_ious(user.id) if i.split.transaction_id in ids]
    home = user.home_currency
    people: dict[str, dict[str, Money]] = {}
    for iou in ious:
        mine = people.setdefault(iou.split.participant_name, {})
        c = iou.outstanding.currency
        mine[c] = mine[c] + iou.outstanding if c in mine else iou.outstanding
    found = await fx.rates_for(rates, home, ((c, today) for m in people.values() for c in m))
    owed: list[Owed] = []
    for name, amounts in sorted(people.items()):
        total: Money | None = Money.zero(home)
        for amount in amounts.values():
            converted = fx.convert(amount, today, home, found).home
            total = total + converted if total is not None and converted is not None else None
        owed.append(Owed(name, sorted(amounts.values(), key=lambda m: m.currency), total))
    return owed


async def balances_for(
    uow: UowFactory, rates: RateSource, user: User, trip: Trip, spent: Spent, today: date
) -> tuple[list[PaidByOther], list[PersonBalance]]:
    """The payments others made, and where the user stands with each person: what they
    owe on the trip's expenses less the user's share of what they paid, at today's
    rates."""
    async with uow() as tx:
        ious = [
            i for i in await tx.ledger.open_ious(user.id) if i.split.transaction_id in spent.ids
        ]
        payments = await tx.trips.list_payments(user.id, trip.id)
    home = user.home_currency
    open_payments = [p for p in payments if not p.settled]
    found = await fx.rates_for(
        rates,
        home,
        [(i.outstanding.currency, today) for i in ious]
        + [(p.amount.currency, today) for p in open_payments],
    )
    tz = ZoneInfo(user.timezone)
    owed_to_me = [
        Debt(
            DebtKind.IOU,
            i.split.id,
            i.split.participant_name,
            i.outstanding,
            fx.convert(i.outstanding, today, home, found).home,
            spent.labels.get(i.split.transaction_id),
            i.expense_occurred_at.astimezone(tz).date(),
        )
        for i in ious
    ]
    owed_by_me = [
        Debt(
            DebtKind.PAYMENT,
            p.id,
            p.person,
            p.my_share,
            fx.convert(p.my_share, today, home, found).home,
            p.note,
            p.paid_on,
        )
        for p in open_payments
    ]
    balances = settle_up(owed_to_me, owed_by_me, home, travellers=trip.companions)
    return payments, balances


async def _fits(uow: UowFactory, rates: RateSource, user: User, trip: Trip, now: datetime) -> bool:
    """Whether what's expected in, less what's expected out (the set-aside included),
    stays at or above zero from today to the day before the trip."""
    today = local_today(user, now)
    end = min(trip.start - timedelta(days=1), today + timedelta(days=cashflow.MAX_DAYS - 1))
    flow = await cashflow.cash_flow(uow, rates, user, today, end, now=now)
    return flow.expected_in >= flow.expected_out


async def trip_view(
    uow: UowFactory, rates: RateSource, user: User, trip_id: UUID, *, now: datetime
) -> TripView:
    trip = await get_trip(uow(), user.id, trip_id)
    return await _view(uow, rates, user, trip, now=now)


async def _salary_schedule(uow: UowFactory, user_id: UserId) -> SalarySchedule | None:
    async with uow() as tx:
        return await tx.planning.get_salary_schedule(user_id)


async def _bookings_and_covers(
    uow: UowFactory, user_id: UserId, trip_id: UUID
) -> tuple[list[Booking], list[Cover]]:
    async with uow() as tx:
        return (
            await tx.trips.list_bookings(user_id, trip_id=trip_id),
            await tx.trips.list_covers(user_id, trip_id),
        )


async def _view(
    uow: UowFactory, rates: RateSource, user: User, trip: Trip, *, now: datetime
) -> TripView:
    today = local_today(user, now)
    home = user.home_currency
    # The reads that don't depend on each other run together, each in a unit of work of its
    # own (one can't be shared between tasks).
    found_spent, schedule, (bookings, covers) = await asyncio.gather(
        spent_on(uow, rates, user, trip),
        _salary_schedule(uow, user.id),
        _bookings_and_covers(uow, user.id, trip.id),
    )
    items, ids = found_spent.items, found_spent.ids
    done: list[date] = []
    ahead: list[date] = []
    if schedule is not None:
        made = trip.created_at.astimezone(ZoneInfo(user.timezone)).date()
        done = paydays(schedule, made, min(today, trip.start - timedelta(days=1)))
        if today + timedelta(days=1) <= trip.start - timedelta(days=1):
            ahead = paydays(schedule, today + timedelta(days=1), trip.start - timedelta(days=1))
    saving = set_aside(trip, done, ahead, home)
    if schedule is not None and trip.set_aside is not None and ahead:
        saving = SetAside(
            saving.per_payday,
            saving.paydays_done,
            saving.paydays_left,
            saving.saved,
            saving.by_start,
            saving.covers_budget,
            saving.suggested,
            await _fits(uow, rates, user, trip, now),
            saving.next_payday,
        )
    tz = ZoneInfo(user.timezone)
    # Each cost, the day its rate is for, and the expense it was logged as. A place to
    # visit without a day isn't booked yet, so its cost isn't counted; a cover's is.
    costed = [
        (b.cost, b.created_at.astimezone(tz).date(), b.transaction_id)
        for b in bookings
        if b.cost and b.scheduled
    ] + [
        (c.cost, c.created_at.astimezone(tz).date(), c.logged_transaction_id)
        for c in covers
        if c.cost
    ]
    found = await fx.rates_for(rates, home, ((cost.currency, d) for cost, d, _ in costed))
    booked = unlogged = Money.zero(home)
    for cost, day, logged_as in costed:
        converted = fx.convert(cost, day, home, found).home
        if converted is None:
            continue
        booked = booked + converted
        if logged_as is None or logged_as not in ids:
            unlogged = unlogged + converted
    spent = spending(trip, items, today, home)
    (payments, balances), owed = await asyncio.gather(
        balances_for(uow, rates, user, trip, found_spent, today),
        _owed(uow, rates, user, ids, today),
    )
    offered = trip.split_evenly and bool(trip.companions)
    to_split = [
        i
        for i in reversed(items)  # newest first
        if offered
        and i.transaction_id in found_spent.unsplit
        and i.transaction_id not in trip.not_split
    ]
    to_spend = trip.budget - spent.spent - unlogged if trip.budget else None
    return TripView(
        trip=trip,
        today=today,
        status=trip.status(today),
        items=items,
        spending=spent,
        saving=saving,
        paid=schedule is not None,
        owed=owed,
        bookings=bookings,
        booked=booked if costed else None,
        booked_unlogged=unlogged if costed else None,
        to_spend=to_spend,
        to_split=to_split,
        just_mine=[i for i in trip.not_split if i in ids],
        paid_by_others=payments,
        balances=balances,
        ready=readiness_of(trip, bookings),
        covers=covers,
    )


def readiness_of(trip: Trip, bookings: list[Booking]) -> Readiness:
    return readiness(
        trip,
        [
            Stay(b.draft.check_in, b.draft.check_out)
            for b in bookings
            if b.draft.kind is BookingKind.HOTEL and b.draft.check_in
        ],
        any(b.draft.kind in (BookingKind.FLIGHT, BookingKind.RAIL) for b in bookings),
    )


async def next_trip(
    uow: UowFactory, rates: RateSource, user: User, *, now: datetime
) -> TripView | None:
    """The trip that's on or coming up, for Home."""
    today = local_today(user, now)
    trips = [
        t for t in await list_trips(uow(), user.id) if t.status(today) is not TripStatus.FINISHED
    ]
    trip = current_or_next(trips, today)
    return await _view(uow, rates, user, trip, now=now) if trip else None


async def to_settle(
    uow: UowFactory, rates: RateSource, user: User, *, now: datetime
) -> list[tuple[Trip, list[Owed]]]:
    """Recently finished trips that people still owe the user for."""
    today = local_today(user, now)
    found: list[tuple[Trip, list[Owed]]] = []
    for trip in await list_trips(uow(), user.id):
        if trip.status(today) is TripStatus.FINISHED and (today - trip.end).days <= SETTLE_DAYS:
            owed = await _owed(
                uow, rates, user, (await spent_on(uow, rates, user, trip)).ids, today
            )
            if owed:
                found.append((trip, owed))
    return found


def plan_lines(
    trip: Trip,
    bookings: list[Booking],
    ready: Readiness,
    status: TripStatus,
    covers: Sequence[Cover] = (),
) -> list[str]:
    """The plan for chat, with no money in it: what's on the itinerary, the places still
    to visit, stops, named days, the to-dos, cover and documents (never what they cost)
    and what the trip still needs."""
    lines: list[str] = []
    on_days = [b for b in bookings if b.scheduled]
    places = [b for b in bookings if not b.scheduled]
    if on_days:
        lines.append("Bookings: " + "; ".join(b.draft.describe() for b in on_days) + ".")
    if places:
        lines.append(
            "Places to visit, not on a day yet: "
            + "; ".join(b.draft.describe() for b in places)
            + "."
        )
    stops = trip.stops or suggest_stops(trip, bookings, {})
    if trip.stops or len(stops) > 1:
        lines.append(
            ("Stops: " if trip.stops else "Stops (from the hotels): ")
            + "; ".join(f"{s.name} {s.start:%a %d %b} to {s.end:%a %d %b}" for s in stops)
            + "."
        )
    if trip.day_labels:
        lines.append(
            "Days: "
            + "; ".join(f"{d:%a %d %b} {label}" for d, label in sorted(trip.day_labels.items()))
            + "."
        )
    open_todos = [t for t in trip.todos if not t.done]
    if open_todos:
        lines.append(
            "To do: "
            + "; ".join(t.text + (f" (due {t.due:%a %d %b})" if t.due else "") for t in open_todos)
            + (
                f". {len(trip.todos) - len(open_todos)} done."
                if len(open_todos) < len(trip.todos)
                else "."
            )
        )
    elif trip.todos:
        lines.append(f"To do: all {len(trip.todos)} done.")
    if covers:
        lines.append("Cover and documents: " + "; ".join(c.describe() for c in covers) + ".")
    if ready.nights_without_stay and status is not TripStatus.FINISHED:
        nights = ", ".join(f"{n:%a %d %b}" for n in ready.nights_without_stay)
        lines.append(f"No place to stay on the itinerary yet for the night of: {nights}.")
    if not ready.has_transport and status is TripStatus.UPCOMING:
        lines.append("No flight or train on the itinerary yet.")
    return lines


def describe_view(view: TripView) -> list[str]:
    """For chat: every figure worked out in code."""
    trip, s, home = view.trip, view.spending, view.spending.spent.currency
    lines = [describe_trip(trip, view.today) + "."]
    spent = f"Spent so far: {s.spent} (the user's own share, in {home})"
    if s.before.is_positive:
        spent += f", of which {s.before} before the trip"
    lines.append(spent + ".")
    if trip.budget and s.left is not None:
        if s.left.is_positive or s.left.is_zero:
            lines.append(f"Left in the budget: {s.left} ({s.percent}% used).")
        else:
            lines.append(f"Over budget by {-s.left} ({s.percent}% used).")
    if s.today is not None:
        lines.append(f"Today: {s.today}.")
    if s.per_day is not None:
        lines.append(f"Average per day so far: {s.per_day}.")
    if s.per_day_left is not None:
        lines.append(f"To stay on budget: about {s.per_day_left} a day for the rest.")
    if s.categories:
        lines.append(
            "By category: "
            + "; ".join(
                f"{c.name} {c.spent}" + (f" (planned {c.planned})" if c.planned else "")
                for c in s.categories
            )
        )
    if s.unconverted:
        lines.append(f"{s.unconverted} expenses have no exchange rate yet and aren't counted.")
    if not view.items:
        lines.append(
            f"No spending found yet: expenses in {trip.currency} between its dates count, "
            "and others can be added to the trip by hand."
        )
    a = view.saving
    if view.status is TripStatus.UPCOMING:
        if a.per_payday and not view.paid:
            lines.append("Setting money aside needs a pay schedule; none is set.")
        elif a.per_payday:
            line = (
                f"Setting aside {a.per_payday} each payday: about {a.saved} so far, "
                f"{a.by_start} by the trip ({a.paydays_left} paydays left)"
            )
            if a.covers_budget is False and a.suggested:
                line += f"; that's short of the budget, {a.suggested} each payday would cover it"
            if a.fits is False:
                line += "; the cash-flow forecast to the trip goes below zero with it"
            lines.append(line + ".")
        elif a.suggested:
            lines.append(
                f"To cover the budget by the trip, set aside about {a.suggested} on each of "
                f"the {a.paydays_left} paydays before it."
            )
    lines += plan_lines(trip, view.bookings, view.ready, view.status, view.covers)
    costed = [c for c in view.covers if c.cost]
    if costed:
        lines.append(
            "Cover costs (counted in what's booked): "
            + "; ".join(
                f"{c.name} {c.cost}, "
                + ("logged as an expense" if c.logged_transaction_id else "not logged yet")
                for c in costed
            )
            + "."
        )
    if view.booked is not None:
        line = f"Booked: {view.booked}"
        if view.booked_unlogged and view.booked_unlogged.is_positive:
            line += f", of which {view.booked_unlogged} isn't logged as an expense yet"
        lines.append(line + ".")
    if view.to_spend is not None and view.booked is not None:
        lines.append(f"Still to spend in the budget after bookings: {view.to_spend}.")
    if view.owed:
        lines.append(
            "Still owed for this trip: "
            + "; ".join(f"{o.name} {', '.join(str(m) for m in o.amounts)}" for o in view.owed)
        )
    if trip.companions:
        lines.append(
            "Costs are split evenly with the people going."
            if trip.split_evenly
            else "Costs are not split evenly by default for this trip."
        )
    if view.to_split:
        total = sum((i.home for i in view.to_split if i.home), Money.zero(home))
        lines.append(
            f"{len(view.to_split)} costs on this trip aren't split yet (about {total} in all); "
            "split_trip_costs splits them evenly."
        )
    paid = [p for p in view.paid_by_others if not p.settled]
    if paid:
        lines.append(
            "Paid by other people, not settled yet: "
            + "; ".join(
                f"{p.person} paid {p.amount}"
                + (f" for {p.note}" if p.note else "")
                + f" (the user's share {p.my_share})"
                for p in paid
            )
            + "."
        )
    if view.balances:
        lines.append(
            "Where the user stands with each person (what they owe less what the user owes "
            "them, in the home currency): "
            + "; ".join(describe_balance(b) for b in view.balances)
            + "."
        )
    return lines


async def _save_packing(
    uow: UnitOfWork, user: User, current: Trip, items: list[PackItem], now: datetime
) -> Trip:
    # Without card or passport numbers, as in the notes.
    private = [PackItem(hide_private(i.text), i.done) for i in items]
    trip = replace(current, packing=clean_list(private), updated_at=now)
    await uow.trips.set_packing(user.id, current.id, trip.packing, now)
    await uow.commit()
    return trip


async def set_packing(
    uow: UnitOfWork, user: User, trip_id: UUID, items: list[PackItem], *, now: datetime
) -> Trip:
    """Replaces the trip's packing list with the one given (ticks included)."""
    async with uow:
        current = await uow.trips.get_trip(user.id, trip_id)
        if current is None:
            raise NotFound("no trip with that id")
        return await _save_packing(uow, user, current, items, now)


async def suggest_packing(
    uow: UnitOfWork,
    user: User,
    trip_id: UUID,
    *,
    latitude: float | None,
    outlook: Outlook | None,
    now: datetime,
) -> Trip:
    """Adds the usual things for a trip like this that aren't on the list yet."""
    async with uow:
        current = await uow.trips.get_trip(user.id, trip_id)
        if current is None:
            raise NotFound("no trip with that id")
        wanted = suggestions(
            abroad=current.currency != user.home_currency,
            nights=current.days - 1,
            season=season(current.start, latitude),
            outlook=outlook,
        )
        have = [i.text.casefold() for i in current.packing]
        # "Passport" is there already when the list has "Passport •••" or "passports".
        added = [PackItem(t) for t in wanted if not any(h.startswith(t.casefold()) for h in have)]
        return await _save_packing(uow, user, current, [*current.packing, *added], now)


class PhotoChoice(StrEnum):
    NEXT = "next"  # another photo of the place
    OFF = "off"  # no photo, the plain cover
    ON = "on"  # photos again


async def choose_photo(
    uow: UnitOfWork, user: User, trip_id: UUID, choice: PhotoChoice, *, now: datetime
) -> Trip:
    """Shows the next of the place's photos (the chosen one, then its runners-up, then
    other seasons'), none at all, or photos again."""
    async with uow:
        trip = await uow.trips.get_trip(user.id, trip_id)
        if trip is None:
            raise NotFound("no trip with that id")
        photo_id, off = trip.photo_id, choice is PhotoChoice.OFF
        if choice is PhotoChoice.NEXT:
            key = place_key(first_place(trip.destination))
            photos = [p for p in await uow.trips.place_photos(key) if p.found]
            current = next((p for p in photos if p.id == trip.photo_id), None)
            of = current.season if current else None
            photos.sort(key=lambda p: (p.season is not of, p.season.value, p.rank))
            if not photos:
                raise InvalidInput("there's no other photo of this place yet")
            at = next((i for i, p in enumerate(photos) if p.id == trip.photo_id), -1)
            photo_id = photos[(at + 1) % len(photos)].id
        await uow.trips.set_photo_choice(user.id, trip_id, photo_id, off=off)
        await uow.commit()
    return replace(trip, photo_id=photo_id, photo_off=off, updated_at=now)
