"""The page the user has open in the web app, as chat may know it.

The web app says which page a message was sent from: a kind (and for a trip or a stock the
id of it, and maybe the open tab and day). That is all it says. This module checks it as the
signed-in user, with the same access rules as the page itself (a trip they were added to
opens; anyone else's is "no such trip"), and builds the label itself from the user's own
data. A label from the client is never read. Anything it can't vouch for, a kind this server
doesn't know yet, a malformed field or a trip they can't open, is no page at all, and the
message goes on as it would from an older client: nothing here ever fails a message or says
whether a trip exists.
"""

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import cast
from uuid import UUID

from nexus.application import trip_access
from nexus.application.features import SPACES, feature_on
from nexus.application.health_consent import require_consent
from nexus.application.ports import UnitOfWork
from nexus.application.space_ports import SpaceUnitOfWork
from nexus.domain.errors import ConsentRequired, InvalidInput, NotFound
from nexus.domain.investments import clean_symbol
from nexus.domain.ledger import User, UserId
from nexus.domain.places import quoted
from nexus.domain.spaces import SpaceId
from nexus.domain.trips import Trip

log = logging.getLogger(__name__)

type UowFactory = Callable[[], UnitOfWork]


class Kind(StrEnum):
    """The pages worth knowing about, named as the web routes are."""

    TODAY = "today"  # /app
    TRIP = "trip"  # /travel/trips/:id
    BUDGET = "budget"  # /accounting/budgets
    LEDGER = "ledger"  # /accounting/ledger
    CASH_FLOW = "cash_flow"  # /accounting/cashflow
    INVESTMENTS = "investments"  # /investment
    STOCK = "stock"  # /investment/stocks/:symbol
    HEALTH = "health"  # /health
    GYM = "gym"  # /health/gym
    SPACE = "space"  # /spaces/:id


# The tabs a page has, by the names in the address; a kind not listed has none.
TABS: dict[Kind, frozenset[str]] = {
    Kind.TRIP: frozenset({"plan", "ideas", "money", "prep"}),
    Kind.GYM: frozenset({"today", "routines", "library", "history"}),
}
MAX_TEXT = 512  # the context as JSON text (a voice note's form field)
MAX_LABEL = 60  # of a trip's destination, which is the user's own text
_UUID_LENGTH = 36


@dataclass(frozen=True, slots=True)
class PageRef:
    """What the client said, checked for shape only: not yet known to be the user's."""

    kind: Kind
    id: str | None = None  # a trip's UUID, or a stock's symbol
    tab: str | None = None
    day: date | None = None


@dataclass(frozen=True, slots=True)
class Page:
    """A page the user may open, with a label built here. ``label`` names the thing on the
    page (a trip's destination and dates, a stock's symbol): a trip's holds the user's own
    text, so it is always quoted when shown to a model."""

    kind: Kind
    label: str | None = None
    id: str | None = None
    tab: str | None = None
    day: date | None = None

    @property
    def trip_id(self) -> UUID | None:
        """The trip this page is about; None for any other page."""
        if self.kind is not Kind.TRIP or self.id is None:
            return None
        try:
            return UUID(self.id)
        except ValueError:
            return None

    @property
    def space_id(self) -> UUID | None:
        """The space this page is about; None for any other page."""
        if self.kind is not Kind.SPACE or self.id is None:
            return None
        try:
            return UUID(self.id)
        except ValueError:
            return None

    def stored(self) -> dict[str, str]:
        """Plain strings, to keep beside a message (see ``agent.open_page``)."""
        parts = {
            "kind": self.kind.value,
            "label": self.label,
            "id": self.id,
            "tab": self.tab,
            "day": self.day.isoformat() if self.day else None,
        }
        return {k: v for k, v in parts.items() if v is not None}

    @classmethod
    def from_stored(cls, raw: object) -> "Page | None":
        """The page ``stored`` made, or None for anything else (nothing is trusted that
        this server didn't write, so a stray value is just no page)."""
        if not isinstance(raw, dict):
            return None
        ref = parse(raw)
        label = raw.get("label")
        if ref is None or not (label is None or isinstance(label, str)):
            return None
        return cls(ref.kind, label[: MAX_LABEL * 2] if label else None, ref.id, ref.tab, ref.day)


def _id(kind: Kind, raw: object) -> str | None:
    """The page's id as text, None for a page that has none. ValueError when it is bad."""
    if kind in (Kind.TRIP, Kind.SPACE):
        if not isinstance(raw, str) or len(raw) != _UUID_LENGTH:
            raise ValueError(f"a {kind.value}'s id is a UUID")
        return str(UUID(raw))
    if kind is Kind.STOCK:
        if not isinstance(raw, str) or len(raw) > 16:
            raise ValueError("a stock's id is its symbol")
        try:
            return clean_symbol(raw)
        except InvalidInput as exc:
            raise ValueError(str(exc)) from exc
    return None  # the other pages have no id; one that is sent is left out


def parse(raw: object) -> PageRef | None:
    """The client's ``context`` as a page reference, or None when it isn't one: not an
    object, a kind this server doesn't know, or a field of the wrong shape. Fields it has
    no use for (a label, say) are left out."""
    if not isinstance(raw, dict):
        return None
    kind = raw.get("kind")
    if not isinstance(kind, str) or kind not in Kind:
        return None
    kind = Kind(kind)
    try:
        page_id = _id(kind, raw.get("id"))
    except ValueError:
        return None
    tab, day = raw.get("tab"), raw.get("day")
    if tab is not None and not (isinstance(tab, str) and tab in TABS.get(kind, frozenset())):
        return None
    if day is not None:
        if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            return None
        try:
            day = date.fromisoformat(day)
        except ValueError:
            return None
    return PageRef(kind, page_id, tab, day)


def parse_text(raw: object) -> PageRef | None:
    """The same for JSON text (a voice note sends its context as a form field)."""
    if not isinstance(raw, str) or len(raw) > MAX_TEXT:
        return None
    try:
        return parse(json.loads(raw))
    except (ValueError, RecursionError):
        return None


def _trip_label(trip: Trip) -> str:
    where = quoted(trip.destination, MAX_LABEL) or "a trip"
    return f"{where}, {trip.start:%d %b %Y} to {trip.end:%d %b %Y}"


async def _space_page(uow: UowFactory, user: User, ref: PageRef) -> Page | None:
    """A space page, if the user has spaces on and the space is theirs; its label is its title.
    One that tracks the body without Health consent is no page, as it is no page to open."""
    if ref.id is None or not await feature_on(uow(), True, user.id, SPACES):
        return None
    work = cast(SpaceUnitOfWork, uow())
    async with work:
        space = await work.spaces.get(UserId(user.id), SpaceId(UUID(ref.id)))
        if space is None:
            return None
        if space.tracks_body:
            try:
                await require_consent(work, user.id, None)
            except ConsentRequired:
                return None
    return Page(ref.kind, quoted(space.title, MAX_LABEL) or "a space", str(space.id))


async def resolve(uow: UowFactory, user: User, ref: PageRef | None) -> Page | None:
    """The page as ``user`` may have it open, with its label; None when there is none or it
    isn't theirs to open. A trip that isn't theirs and one that doesn't exist look the same.
    Never raises: the page only helps, so a failure here is no page."""
    if ref is None:
        return None
    try:
        if ref.kind is Kind.TRIP:
            if ref.id is None:  # pragma: no cover - parse needs one
                return None
            found = await trip_access.found_by_id(uow, user, UUID(ref.id))
            return Page(ref.kind, _trip_label(found.trip), str(found.trip.id), ref.tab, ref.day)
        if ref.kind is Kind.SPACE:
            return await _space_page(uow, user, ref)
        label = ref.id if ref.kind is Kind.STOCK else None
        return Page(ref.kind, label, ref.id, ref.tab, ref.day)
    except NotFound:
        return None
    except Exception:
        log.exception("could not check the open page")
        return None


async def open_trip(uow: UowFactory, user: User, page: Page | None) -> trip_access.Found | None:
    """The trip the page is about, if it is one the user can still open now: the one a trip
    tool uses when the user names none. None for any other page, and for a trip they can no
    longer reach (removed from it, or it was deleted)."""
    trip_id = page.trip_id if page else None
    if trip_id is None:
        return None
    try:
        return await trip_access.found_by_id(uow, user, trip_id)
    except NotFound:
        return None
