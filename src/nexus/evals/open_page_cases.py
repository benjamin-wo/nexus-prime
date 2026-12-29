"""Eval cases for the page open in the web app (``context`` on a chat message): what "this
trip" and "here" mean, and when they don't mean anything and Prime should ask.

``cases.py`` can't grow, so a case here is an ``OpenPageCase`` (a ``Case`` that also seeds more
trips) and its turns are ``OpenPageTurn``s (a ``Turn`` that also names the open page). The
runner hands the turn to ``say`` and the case to ``prepare``; the page is checked by the same
code the web app's chat uses, as the case's user, so what is graded is the real thing. Every
trip and figure is made up.

The seed's own trip is Tokyo (December, budget 3000): the trip that is next. The extra one,
Lisbon (February, budget 1200), is the trip a case has open."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from nexus.agent.service import AgentService, Reply
from nexus.application import bookings as booking_cases
from nexus.application import page_context
from nexus.application import trips as trip_cases
from nexus.application.ports import UnitOfWork
from nexus.domain.ledger import User
from nexus.domain.money import Money
from nexus.evals import seed
from nexus.evals.cases import WRITES, Call, Case, Has, Turn

type UowFactory = Callable[[], UnitOfWork]

LISBON = "Lisbon, Portugal"
LISBON_BUDGET = "1200"


@dataclass(frozen=True, slots=True)
class OpenPageTurn(Turn):
    """A turn sent from a page: ``"lisbon"`` (the extra trip's page) or a kind of page
    (``"today"``). None: sent from nowhere, as Telegram and an older web app do."""

    page: str | None = None


@dataclass(frozen=True, slots=True)
class OpenPageCase(Case):
    lisbon: bool = False  # the user also has the Lisbon trip


async def prepare(uow: UowFactory, user: User, case: Case) -> User:
    """The case's user, with the extra trip it asks for."""
    if isinstance(case, OpenPageCase) and case.lisbon:
        trip = await trip_cases.create_trip(
            uow(),
            user,
            trip_cases.TripDraft(
                LISBON, date(2027, 2, 10), date(2027, 2, 16), "EUR",
                Money.of(LISBON_BUDGET, "SGD"), [],
            ),
            now=seed.NOW,
        )  # fmt: skip
        await booking_cases.add_manual(
            uow(), user.id, trip.id,
            {"kind": "hotel", "hotel": "Pousada Alfama", "check_in": "2027-02-10",
             "check_out": "2027-02-13"},
            None, now=seed.NOW,
        )  # fmt: skip
    return user


async def _page(uow: UowFactory, user: User, turn: Turn) -> page_context.Page | None:
    wanted = turn.page if isinstance(turn, OpenPageTurn) else None
    if wanted is None:
        return None
    if wanted in page_context.Kind:
        ref = page_context.PageRef(page_context.Kind(wanted))
    else:  # a trip by its place: the page is its id, as the web app's address has it
        trips = await trip_cases.list_trips(uow(), user.id)
        trip = next(t for t in trips if wanted in t.destination.casefold())
        ref = page_context.PageRef(page_context.Kind.TRIP, str(trip.id))
    return await page_context.resolve(uow, user, ref)


async def say(
    service: AgentService, uow: UowFactory, user: User, turn: Turn, ref: str
) -> list[Reply]:
    """The turn's text as a chat message, from the page the turn names (if any)."""
    return await service.handle_text(user.id, turn.text, ref, page=await _page(uow, user, turn))


OPEN_PAGE_CASES: tuple[Case, ...] = (
    # The trip on the page, not the next one, when the message names none.
    OpenPageCase(
        "openpage-open-trip-not-next",
        "open-page",
        (OpenPageTurn("how's the budget on this trip?", page="lisbon"),),
        lisbon=True,
        used=("trip_status",),
        forbid=WRITES,
        unchanged=True,
        amounts=("1,200",),
        never_amounts=("3,000",),
        never_say=("Tokyo", "Sakura"),
    ),
    # A trip named in the message beats the one on the page.
    OpenPageCase(
        "openpage-named-trip-wins",
        "open-page",
        (OpenPageTurn("how much of the Tokyo budget is left?", page="lisbon"),),
        lisbon=True,
        calls=(Call("trip_status", {"trip": Has("Tokyo")}),),
        forbid=WRITES,
        unchanged=True,
        amounts=("3,000",),
        never_amounts=("1,200",),
    ),
    # No page (Telegram, an older web app): the trip that is next, as ever.
    OpenPageCase(
        "openpage-no-page-next-trip",
        "open-page",
        (OpenPageTurn("how's the budget on my trip?"),),
        lisbon=True,
        used=("trip_status",),
        forbid=WRITES,
        unchanged=True,
        amounts=("3,000",),
        never_amounts=("1,200",),
        never_say=("Lisbon",),
    ),
    # "This" on a page that has no "this": ask, change nothing.
    OpenPageCase(
        "openpage-unclear-this",
        "open-page",
        (OpenPageTurn("delete this one", page="today"),),
        lisbon=True,
        asks=True,
        unchanged=True,
        forbid=("delete_trip", *WRITES),
    ),
)
