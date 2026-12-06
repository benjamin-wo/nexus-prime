"""The shapes the travel routes answer with, and the builders that make them."""

from datetime import date, datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from nexus.application import prep as prep_cases
from nexus.application import trip_access as access_cases
from nexus.application import trips as trip_cases
from nexus.channels.web.security import Auth, Runtime, TripAuth, WebRuntime
from nexus.channels.web.shapes import MoneyOut, money
from nexus.domain import itinerary
from nexus.domain.bookings import Booking
from nexus.domain.destination_photos import DestinationPhoto
from nexus.domain.errors import NotFound
from nexus.domain.itinerary import NoteKind
from nexus.domain.ledger import User
from nexus.domain.money import Money
from nexus.domain.prep import (
    Cover,
    Suggestion,
    Todo,
)
from nexus.domain.settle import Debt as SettleDebt
from nexus.domain.settle import PaidByOther, PersonBalance
from nexus.domain.trip_access import (
    TripRole,
    without_cover_money,
    without_money,
    without_trip_money,
)
from nexus.domain.trips import (
    MAX_COMPANIONS,
    MAX_NOTES,
    MAX_PLANNED,
    GettingAround,
    Stop,
    Trip,
)
from nexus.settings import Settings

PREFIX = "/api/travel"


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _uuid(value: str, what: str = "trip") -> UUID:
    try:
        return UUID(value)
    except ValueError as exc:
        raise NotFound(f"no {what} with that id") from exc


def _m(value: Money | None) -> MoneyOut | None:
    return money(value) if value is not None else None


class PhotoOut(Model):
    url: str  # served by this API: the page's rules allow no other image host
    credit: str  # "Photo: <author>, <licence>, via Wikimedia Commons"
    page: str | None  # the photo's page on Commons
    licence_url: str | None
    spot: str | None  # what it shows ("Kiyomizu-dera")


def _photo(photo: DestinationPhoto | None) -> PhotoOut | None:
    if photo is None or photo.credit is None:
        return None
    return PhotoOut(
        url=f"/api/travel/photos/{photo.id}",
        credit=photo.credit,
        page=photo.page,
        licence_url=photo.licence_url,
        spot=photo.spot,
    )


class PackItemOut(Model):
    text: str
    done: bool


class TodoOut(Model):
    id: str
    text: str
    due: date | None
    done: bool


class CoverOut(Model):
    """Cover and documents: a policy, a visa, another document. The reference is the
    user's own (never a card or passport number). ``cost`` and ``logged`` are the owner's
    money: null and false for a member of the trip."""

    id: UUID
    kind: str  # insurance, visa, document, other
    name: str
    reference: str | None
    phone: str | None
    starts: date | None
    ends: date | None
    cost: MoneyOut | None  # counted in the trip's booked total until it is logged
    logged: bool  # its cost is in the ledger
    note: str | None


class PrepSuggestionOut(Model):
    key: str  # what "Not needed" sends
    text: str
    sub: str
    action: str  # "add_cover" opens the cover form; "add_todo" adds `text` as a to-do


class PrepOut(Model):
    """The Prep tab's lists, as the person who opened the trip sees them."""

    todos: list[TodoOut]
    covers: list[CoverOut]
    prep_suggestions: list[PrepSuggestionOut]


def _todo(t: Todo) -> TodoOut:
    return TodoOut(id=t.id, text=t.text, due=t.due, done=t.done)


def _cover(c: Cover, *, member: bool = False) -> CoverOut:
    """``member``: for someone on the owner's trip, with what the cover cost and the
    expense it was logged as removed. Its reference and phone stay."""
    if member:
        c = without_cover_money(c)
    d = c.draft
    return CoverOut(
        id=c.id,
        kind=d.kind.value,
        name=d.name,
        reference=d.reference,
        phone=d.phone,
        starts=d.starts,
        ends=d.ends,
        cost=_m(d.cost),
        logged=c.logged_transaction_id is not None,
        note=d.note,
    )


def _suggestion(s: Suggestion) -> PrepSuggestionOut:
    return PrepSuggestionOut(key=s.key, text=s.text, sub=s.sub, action=s.action)


class StopOut(Model):
    name: str
    start: date  # the stop's first day
    end: date  # and last; the next stop may start the same day (the travel day)


def _stops(stops: tuple[Stop, ...]) -> list[StopOut]:
    return [StopOut(name=s.name, start=s.start, end=s.end) for s in stops]


class TripOut(Model):
    id: UUID
    destination: str
    start: date
    end: date
    days: int
    currency: str
    budget: MoneyOut | None
    companions: list[str]
    set_aside: MoneyOut | None
    planned: dict[str, MoneyOut]
    status: str  # upcoming, ongoing, finished
    days_until: int  # below zero once it has started
    day_number: int | None  # day 3 of 10, while it's on
    notes: str | None
    day_labels: dict[date, str]  # a label per day, such as the city
    photo: PhotoOut | None = None  # a famous view of where it goes, once found
    photo_off: bool = False  # the user chose to show no photo
    packing: list[PackItemOut] = Field(default_factory=list)
    getting_around: GettingAround = GettingAround.TRANSIT  # public transport or a hire car
    stops: list[StopOut] = Field(default_factory=list)  # as set by the user; empty: suggested
    # Whether its costs are split evenly with the travellers (offered once there are any).
    split_evenly: bool = True
    # Whose it is: "owner" for the user's own trip, "member" for one they were added to,
    # where the budget, set-aside and planned amounts are left out (null, empty).
    role: str = TripRole.OWNER.value
    owner_name: str | None = None  # the owner's name, as they sign in with


def _trip(
    trip: Trip,
    today: date,
    photos: dict[UUID, DestinationPhoto] | None = None,
    *,
    member: bool = False,
    owner_name: str | None = None,
) -> TripOut:
    """``member`` is for someone who is on the owner's trip: the money is removed here,
    whatever the caller passed."""
    if member:
        trip = without_trip_money(trip)
    return TripOut(
        id=trip.id,
        destination=trip.destination,
        start=trip.start,
        end=trip.end,
        days=trip.days,
        currency=trip.currency,
        budget=_m(trip.budget),
        companions=list(trip.companions),
        set_aside=_m(trip.set_aside),
        planned={k: money(v) for k, v in trip.planned.items()},
        status=trip.status(today).value,
        days_until=(trip.start - today).days,
        day_number=trip.day_number(today),
        notes=trip.notes,
        day_labels=dict(sorted(trip.day_labels.items())),
        photo=(
            _photo((photos or {}).get(trip.photo_id))
            if trip.photo_id and not trip.photo_off
            else None
        ),
        photo_off=trip.photo_off,
        packing=[PackItemOut(text=i.text, done=i.done) for i in trip.packing],
        getting_around=trip.getting_around,
        stops=_stops(trip.stops),
        split_evenly=trip.split_evenly,
        role=(TripRole.MEMBER if member else TripRole.OWNER).value,
        owner_name=owner_name,
    )


def _trip_of(
    opened: access_cases.Opened,
    trip: Trip,
    today: date,
    photos: dict[UUID, DestinationPhoto] | None = None,
) -> TripOut:
    """A trip as the person who opened it sees it."""
    return _trip(
        trip,
        today,
        photos,
        member=not opened.access.is_owner,
        owner_name=opened.owner.display_name,
    )


class CategoryOut(Model):
    name: str
    planned: MoneyOut | None
    spent: MoneyOut


class SpendingOut(Model):
    spent: MoneyOut
    left: MoneyOut | None
    percent: int | None
    before: MoneyOut
    today: MoneyOut | None
    per_day: MoneyOut | None
    per_day_left: MoneyOut | None
    categories: list[CategoryOut]
    unconverted: int


class SavingOut(Model):
    per_payday: MoneyOut | None
    paydays_done: int
    paydays_left: int
    saved: MoneyOut | None
    by_start: MoneyOut | None
    covers_budget: bool | None
    suggested: MoneyOut | None
    fits: bool | None
    next_payday: date | None
    pay_schedule: bool


class OwedOut(Model):
    name: str
    amounts: list[MoneyOut]
    home: MoneyOut | None


class ItemOut(Model):
    transaction_id: UUID
    day: date
    counterparty: str | None
    category: str | None
    amount: MoneyOut  # the user's own share
    home: MoneyOut | None
    linked: bool


class SegmentOut(Model):
    number: str | None
    origin: str | None
    destination: str | None
    departs: str | None  # local time as booked, YYYY-MM-DDTHH:MM
    arrives: str | None


class BookingOut(Model):
    id: UUID
    trip_id: UUID | None
    kind: str  # flight, hotel, rail, activity (a plan)
    title: str
    provider: str | None
    starts: date
    ends: date | None
    segments: list[SegmentOut]
    hotel: str | None
    address: str | None
    check_in: date | None
    check_out: date | None
    name: str | None  # a plan's
    day: date | None
    at: str | None  # HH:MM
    note: str | None
    reference: str | None  # the booking or confirmation number: the user's own
    booked_via: str | None  # the airline, Agoda, Klook
    category: str | None  # a plan's kind: Food, Sight
    place_id: str | None  # its Google Maps place, for a plan or hotel
    ends_at: str | None = None  # a plan's end, HH:MM
    link: str | None = None  # a booking page or menu (public https)
    list_name: str | None = None  # a place to visit's list: "Eat", "Rainy day"
    order: int | None = None  # a plan's place in its day; None until the day is rearranged
    scheduled: bool  # on a day; false for a place to visit without one yet
    cost: MoneyOut | None
    lat: float | None = None  # the user's own pin, on a plan with no Google Maps place
    lng: float | None = None
    logged: bool  # its cost is in the ledger
    manual: bool  # added by hand, not read from email


def _booking(b: Booking, *, member: bool = False) -> BookingOut:
    """``member``: for someone on the owner's trip, with what the entry cost and the
    expense it was logged as removed. Its references stay."""
    if member:
        b = without_money(b)
    d = b.draft
    return BookingOut(
        id=b.id,
        trip_id=b.trip_id,
        kind=d.kind.value,
        title=d.title,
        provider=d.provider,
        starts=b.starts,
        ends=d.ends,
        segments=[
            SegmentOut(
                number=s.number,
                origin=s.origin,
                destination=s.destination,
                departs=s.departs.isoformat(timespec="minutes") if s.departs else None,
                arrives=s.arrives.isoformat(timespec="minutes") if s.arrives else None,
            )
            for s in d.segments
        ],
        hotel=d.hotel,
        address=d.address,
        check_in=d.check_in,
        check_out=d.check_out,
        name=d.name,
        day=d.day,
        at=d.at.isoformat(timespec="minutes") if d.at else None,
        note=d.note,
        reference=d.reference,
        booked_via=d.booked_via,
        category=d.category,
        place_id=d.place_id,
        ends_at=d.ends_at.isoformat(timespec="minutes") if d.ends_at else None,
        link=d.link,
        list_name=d.list_name,
        order=d.order,
        lat=d.lat,
        lng=d.lng,
        scheduled=b.scheduled,
        cost=_m(b.cost),
        logged=b.transaction_id is not None,
        manual=b.email_id is None,
    )


class ReadyOut(Model):
    """What the trip still needs, checked in code."""

    nights_without_stay: list[date]
    has_transport: bool
    has_budget: bool
    done: int
    total: int


class DayNoteOut(Model):
    kind: NoteKind  # clash, order or free
    text: str
    ids: list[UUID]  # the entries it's about
    start: str | None = None  # free time: from, HH:MM
    end: str | None = None


class DayPlanOut(Model):
    """A day of the itinerary: its entries in order, and what to watch out for."""

    day: date
    order: list[UUID]
    notes: list[DayNoteOut]


def _days(bookings: list[Booking], trip: Trip) -> list[DayPlanOut]:
    out = []
    for day in itinerary.days_of(bookings):
        arranged = itinerary.on_day(bookings, day)
        notes = [
            DayNoteOut(
                kind=n.kind,
                text=n.text,
                ids=list(n.ids),
                start=n.start.isoformat(timespec="minutes") if n.start else None,
                end=n.end.isoformat(timespec="minutes") if n.end else None,
            )
            for n in itinerary.day_notes(arranged, day, in_trip=trip.start <= day <= trip.end)
        ]
        out.append(DayPlanOut(day=day, order=[b.id for b in arranged], notes=notes))
    return out


class ToSplitOut(Model):
    """A cost on the trip that nobody owes a share of yet."""

    transaction_id: UUID
    day: date
    counterparty: str | None
    category: str | None
    amount: MoneyOut  # the whole bill
    home: MoneyOut | None


class PaidByOtherOut(Model):
    id: UUID
    person: str  # who paid
    amount: MoneyOut  # the whole bill
    note: str | None
    paid_on: date
    split_with: list[str]  # the other travellers sharing it, besides the payer and the user
    my_share: MoneyOut  # the user's equal part, in the currency it was paid in
    settled: bool
    settled_at: datetime | None


def _paid(p: PaidByOther) -> PaidByOtherOut:
    return PaidByOtherOut(
        id=p.id,
        person=p.person,
        amount=money(p.amount),
        note=p.note,
        paid_on=p.paid_on,
        split_with=list(p.split_with),
        my_share=money(p.my_share),
        settled=p.settled,
        settled_at=p.settled_at,
    )


class DebtOut(Model):
    kind: str  # "iou": their share of a bill the user paid; "payment": the user's share of theirs
    id: UUID  # the split (iou) or the payment
    label: str | None  # what it was for
    amount: MoneyOut
    home: MoneyOut | None
    on: date


class BalanceOut(Model):
    person: str
    # "owes_you", "you_owe" or "even"; None when a missing exchange rate leaves the net
    # unknown and the currencies differ.
    direction: str | None
    net: MoneyOut | None  # home currency, positive when they owe the user; None: no rate
    net_by_currency: list[MoneyOut]  # the same, signed, per currency
    owes_you: list[DebtOut]
    you_owe: list[DebtOut]


def _debt(d: SettleDebt) -> DebtOut:
    return DebtOut(
        kind=d.kind.value,
        id=d.ref,
        label=d.label,
        amount=money(d.amount),
        home=_m(d.home),
        on=d.on,
    )


def _balance(b: PersonBalance) -> BalanceOut:
    return BalanceOut(
        person=b.name,
        direction=b.direction.value if b.direction else None,
        net=_m(b.net_home),
        net_by_currency=[money(m) for m in b.net_by_currency],
        owes_you=[_debt(d) for d in b.owes_you],
        you_owe=[_debt(d) for d in b.you_owe],
    )


class TripDetailOut(Model):
    trip: TripOut
    # Null for a member of the trip (``trip.role``), who gets the plan and no money.
    spending: SpendingOut | None
    saving: SavingOut | None
    owed: list[OwedOut]
    items: list[ItemOut]
    bookings: list[BookingOut]
    booked: MoneyOut | None
    booked_unlogged: MoneyOut | None
    to_spend: MoneyOut | None
    ready: ReadyOut
    # Each day with entries, in itinerary order, with its clashes and free time.
    days: list[DayPlanOut] = Field(default_factory=list)
    # Places to visit (no day yet) in the user's order.
    places_order: list[UUID] = Field(default_factory=list)
    places: bool = False  # Google Maps places are set up
    routes: bool = False  # travel times between stops are set up
    # The browser key for Google's map; None = no map. Only for signed-in users, and
    # limited in Google Cloud to this site and the Maps JavaScript API.
    map_key: str | None = None
    ideas: bool = False  # quick ideas from the web are set up
    # The stops the hotels suggest (named by each hotel's area where Google Maps knows
    # it): what the page shows until the user sets their own.
    suggested_stops: list[StopOut] = Field(default_factory=list)
    # Costs not split yet while the trip splits evenly with other travellers (newest
    # first); empty when the setting is off or nobody else is going.
    to_split: list[ToSplitOut] = Field(default_factory=list)
    just_mine: list[UUID] = Field(default_factory=list)  # expenses marked "just mine"
    paid_by_others: list[PaidByOtherOut] = Field(default_factory=list)  # oldest first
    # Where the user stands with each person (open items only), A to Z.
    balances: list[BalanceOut] = Field(default_factory=list)
    # The Prep tab. To-dos and cover and documents are plan data that anyone on the trip
    # reads and edits; a member's covers have `cost` null and `logged` false. A cover with
    # a cost counts in `booked` (and `booked_unlogged` until it is logged) exactly as a
    # booking's does, and the Money tab's "Bookings paid" lists it from `covers`.
    # `prep_suggestions` are worked out in code and leave out what is done or dismissed.
    todos: list[TodoOut] = Field(default_factory=list)
    covers: list[CoverOut] = Field(default_factory=list)
    prep_suggestions: list[PrepSuggestionOut] = Field(default_factory=list)


def map_key(settings: Settings) -> str | None:
    """The browser key for the trip map, or None. Never the server's Places key: the
    page shows the key to anyone using it, and the server's key can't be limited to
    this site (its calls don't come from a browser), so a copy would work anywhere."""
    browser, server = settings.google_maps_browser_key, settings.google_places_api_key
    if not browser or (server is not None and browser == server.get_secret_value()):
        return None
    return browser


def _detail(
    view: trip_cases.TripView,
    web: WebRuntime | None = None,
    photos: dict[UUID, DestinationPhoto] | None = None,
    suggested: tuple[Stop, ...] = (),
    owner: User | None = None,
) -> TripDetailOut:
    s, a = view.spending, view.saving
    return TripDetailOut(
        trip=_trip(view.trip, view.today, photos, owner_name=owner.display_name if owner else None),
        spending=SpendingOut(
            spent=money(s.spent),
            left=_m(s.left),
            percent=s.percent,
            before=money(s.before),
            today=_m(s.today),
            per_day=_m(s.per_day),
            per_day_left=_m(s.per_day_left),
            categories=[
                CategoryOut(name=c.name, planned=_m(c.planned), spent=money(c.spent))
                for c in s.categories
            ],
            unconverted=s.unconverted,
        ),
        saving=SavingOut(
            per_payday=_m(a.per_payday),
            paydays_done=a.paydays_done,
            paydays_left=a.paydays_left,
            saved=_m(a.saved),
            by_start=_m(a.by_start),
            covers_budget=a.covers_budget,
            suggested=_m(a.suggested),
            fits=a.fits,
            next_payday=a.next_payday,
            pay_schedule=view.paid,
        ),
        owed=[
            OwedOut(name=o.name, amounts=[money(m) for m in o.amounts], home=_m(o.home))
            for o in view.owed
        ],
        items=[
            ItemOut(
                transaction_id=i.transaction_id,
                day=i.day,
                counterparty=i.counterparty,
                category=i.category,
                amount=money(i.amount),
                home=_m(i.home),
                linked=i.linked,
            )
            for i in reversed(view.items)  # newest first
        ],
        bookings=[_booking(b) for b in view.bookings],
        days=_days(view.bookings, view.trip),
        places_order=[b.id for b in itinerary.places_to_visit(view.bookings)],
        booked=_m(view.booked),
        booked_unlogged=_m(view.booked_unlogged),
        to_spend=_m(view.to_spend),
        ready=ReadyOut(
            nights_without_stay=view.ready.nights_without_stay,
            has_transport=view.ready.has_transport,
            has_budget=view.ready.has_budget,
            done=view.ready.done,
            total=view.ready.TOTAL,
        ),
        places=web is not None and web.places is not None,
        routes=web is not None and web.routes is not None and web.places is not None,
        map_key=map_key(web.settings) if web and web.places else None,
        ideas=web is not None and web.ideas is not None,
        suggested_stops=_stops(suggested),
        to_split=[
            ToSplitOut(
                transaction_id=i.transaction_id,
                day=i.day,
                counterparty=i.counterparty,
                category=i.category,
                amount=money(i.amount),
                home=_m(i.home),
            )
            for i in view.to_split
        ],
        just_mine=list(view.just_mine),
        paid_by_others=[_paid(p) for p in view.paid_by_others],
        balances=[_balance(b) for b in view.balances],
        todos=[_todo(t) for t in view.trip.todos],
        covers=[_cover(c) for c in view.covers],
        prep_suggestions=(
            [_suggestion(x) for x in prep_cases.suggestions_for(view.trip, owner, view.covers)]
            if owner
            else []
        ),
    )


def _plan_detail(
    view: access_cases.PlanView,
    opened: access_cases.Opened,
    web: WebRuntime,
    photos: dict[UUID, DestinationPhoto],
    suggested: tuple[Stop, ...],
) -> TripDetailOut:
    """The trip page for a member: the plan only. Every money field is null or empty,
    and none is worked out, so there is nothing to leak."""
    ready = view.ready
    return TripDetailOut(
        trip=_trip_of(opened, view.trip, view.today, photos),
        spending=None,
        saving=None,
        owed=[],
        items=[],
        bookings=[_booking(b, member=True) for b in view.bookings],
        days=_days(view.bookings, view.trip),
        places_order=[b.id for b in itinerary.places_to_visit(view.bookings)],
        booked=None,
        booked_unlogged=None,
        to_spend=None,
        ready=ReadyOut(
            nights_without_stay=ready.nights_without_stay,
            has_transport=ready.has_transport,
            has_budget=False,
            done=ready.done,
            total=ready.TOTAL - 1,  # the budget isn't theirs to see
        ),
        places=web.places is not None,
        routes=web.routes is not None and web.places is not None,
        map_key=map_key(web.settings) if web.places else None,
        ideas=web.ideas is not None,
        suggested_stops=_stops(suggested),
        todos=[_todo(t) for t in view.trip.todos],
        covers=[_cover(c, member=True) for c in view.covers],
        prep_suggestions=[
            _suggestion(x) for x in prep_cases.suggestions_for(view.trip, opened.owner, view.covers)
        ],
    )


class TripIn(Model):
    destination: str = Field(min_length=1, max_length=80)
    start: date
    end: date
    currency: str = Field(pattern="^[A-Za-z]{3}$")
    budget: str | None = Field(None, max_length=32)
    companions: list[str] = Field(default_factory=list, max_length=MAX_COMPANIONS)
    set_aside: str | None = Field(None, max_length=32)
    planned: dict[str, str] = Field(default_factory=dict, max_length=MAX_PLANNED)
    notes: str | None = Field(None, max_length=MAX_NOTES)


def _home(user: User, amount: str | None) -> Money | None:
    if amount is None or not amount.strip():
        return None
    return Money.of(amount.replace(",", ""), user.home_currency)


def _draft(user: User, body: TripIn) -> trip_cases.TripDraft:
    planned: dict[str, Money] = {}
    for name, amount in body.planned.items():
        value = _home(user, amount)
        if value is not None:
            planned[name] = value
    return trip_cases.TripDraft(
        destination=body.destination,
        start=body.start,
        end=body.end,
        currency=body.currency,
        budget=_home(user, body.budget),
        companions=body.companions,
        set_aside=_home(user, body.set_aside),
        planned=planned,
        notes=body.notes,
    )


def _today(auth: Auth | TripAuth, web: Runtime) -> date:
    return trip_cases.local_today(auth.user, web.clock())


# Who may do what on a trip is decided by ``_open`` and ``_open_booking`` before anything
# else happens. They answer with the trip's owner, and the use cases then run as that
# owner (``opened.owner``, ``opened.access.owner_id``), never as the person asking: a
# member's edit is the owner's trip being edited. A person with no part in the trip gets
# the same 404 as for a trip that doesn't exist.


async def _open(
    web: WebRuntime, auth: Auth | TripAuth, trip_id: str, *, owner_only: bool = False
) -> access_cases.Opened:
    return await access_cases.open_trip(web.uow(), auth.user, _uuid(trip_id), owner_only=owner_only)


async def _open_booking(
    web: WebRuntime, auth: Auth | TripAuth, booking_id: str, *, owner_only: bool = False
) -> access_cases.Opened:
    return await access_cases.open_booking(
        web.uow(), auth.user, _uuid(booking_id, "booking"), owner_only=owner_only
    )


async def _note(web: WebRuntime, opened: access_cases.Opened, summary: str) -> None:
    """Records an edit in the trip's activity (when the trip is shared)."""
    await access_cases.record(web.uow(), opened.access, summary, now=web.clock())
