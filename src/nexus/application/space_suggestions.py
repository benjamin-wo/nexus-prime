"""What the chat's suggestions know and remember (ADR 0009, plan Phase 4).

Prime may suggest filing a message into a space, ask a short question when it is not clear it
belongs there, or offer a new space for a real goal (``agent.space_suggestions`` decides;
``agent.space_suggest_service`` shows it). This module is the part that reads and writes the
user's own data:

- ``cards``: the user's active spaces as a suggestion sees them (their items and results), the
  ones they said "Don't suggest this" to left out, a space that tracks the body left out without
  Health consent (``list_spaces`` already does that).
- ``read_state``: whether suggestions are on, how many were shown in the user's own day, and what
  they said no to.
- ``record_shown``, ``never_spaces``, ``never_subject``, ``not_now``, ``set_enabled``, ``reset``:
  what each tap and each switch writes. A row holds a kind, a space or a short normalised
  subject key, and dates, never a message, a figure or a name (``space_suggestions``, 0096).

The limits live here: two suggestions a day in the user's own day, and a "Not now" quiets its
subject for 14 days.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from nexus.application import spaces as space_cases
from nexus.application.ports import LedgerQuery, UnitOfWork
from nexus.application.space_match import CLOSE, share, word_set
from nexus.application.space_ports import SpaceUnitOfWork
from nexus.application.space_suggestion_ports import (
    NEVER,
    NOT_NOW,
    OFF,
    SHOWN,
    Mark,
    SuggestionUnitOfWork,
)
from nexus.domain.errors import NotFound
from nexus.domain.ledger import Direction, User, UserId
from nexus.domain.spaces import ItemData, ItemId, SpaceId, SpaceStatus

type UowFactory = Callable[[], UnitOfWork]

DAILY_LIMIT = 2  # suggestions shown in the user's own day
NOT_NOW_DAYS = 14  # a "Not now" quiets its subject this long
MAX_CARDS = 6  # active spaces a suggestion looks at, the most recently changed
MAX_SUBJECT = 40  # characters of a subject key
PAID_WITHIN = timedelta(minutes=5)  # an expense this recent, said in the same breath, is the one
PAID_LOOKED_AT = 10  # of the latest expenses
SHOWN_KEPT = timedelta(days=2)  # a ``shown`` row is only needed for the day it was shown on


@dataclass(frozen=True, slots=True)
class Card:
    """A space as a suggestion sees it: its title, goal date and every item it holds (results
    too, so a result already filed is not filed again)."""

    id: SpaceId
    title: str
    goal_date: date | None
    items: tuple[tuple[ItemId, ItemData], ...]
    body: bool = False  # it tracks the user's body: health data, needs their Health consent

    @property
    def kinds(self) -> frozenset[str]:
        """The item kinds the space already has."""
        return frozenset(d.kind for _, d in self.items)


@dataclass(frozen=True, slots=True)
class State:
    enabled: bool
    shown_today: int
    never_spaces: frozenset[UUID]
    quiet_subjects: tuple[str, ...]  # ``never`` and live ``not_now`` subject keys


@dataclass(frozen=True, slots=True)
class Switch:
    """What Settings shows: the on/off switch and how many "no"s the user has said."""

    enabled: bool
    blocked: int


def _work(uow: UnitOfWork) -> SuggestionUnitOfWork:
    # ``UnitOfWork`` is at its size limit (see space_suggestion_ports.py), so the repository
    # lives on the SQL unit of work and is named here, not on the protocol.
    return cast(SuggestionUnitOfWork, uow)


def start_of_day(now: datetime, zone: str) -> datetime:
    """Midnight at the start of the user's own day, as an instant."""
    tz = ZoneInfo(zone)
    day = now.astimezone(tz).date()
    return datetime.combine(day, time.min, tzinfo=tz)


# --- subjects ---------------------------------------------------------------------------------


def subject_key(goal: str) -> str:
    """A short normalised key for what a goal is about: the roots of its words, sorted, so
    'learn Spanish' and 'Spanish learning' meet. At most 40 characters, whole words."""
    key = ""
    for word in sorted(word_set(goal)):
        if len(f"{key} {word}".strip()) > MAX_SUBJECT:
            break
        key = f"{key} {word}".strip()
    return key


def same_subject(key: str, other: str) -> bool:
    """Whether two subject keys are about the same thing: half or more of the shorter's words."""
    a, b = frozenset(key.split()), frozenset(other.split())
    return bool(a and b) and share(a, b, min(len(a), len(b))) >= CLOSE


def covers(card_words: frozenset[str], goal: str) -> bool:
    """Whether a space's own words (its title and what it tracks) already cover a goal."""
    wanted = word_set(goal)
    return bool(wanted) and share(card_words, wanted, len(wanted)) >= CLOSE


def words_of(card: Card) -> frozenset[str]:
    """The roots of the words a space is about: its title, and the labels of what it holds."""
    found = set(word_set(card.title))
    for _, data in card.items:
        label = getattr(data, "label", None) or getattr(data, "title", None)
        if isinstance(label, str) and data.kind in ("measure", "task", "cost"):
            found |= word_set(label)
    return frozenset(found)


# --- reading ----------------------------------------------------------------------------------


async def read_state(uow: UnitOfWork, user: User, *, now: datetime) -> State:
    """The user's switch, today's count and what they said no to."""
    work = _work(uow)
    async with work:
        marks = await work.space_suggestions.live(user.id, now)
        shown = await work.space_suggestions.shown_since(user.id, start_of_day(now, user.timezone))
    return State(
        enabled=not any(m.kind == OFF for m in marks),
        shown_today=shown,
        never_spaces=frozenset(m.space_id for m in marks if m.kind == NEVER and m.space_id),
        quiet_subjects=tuple(m.subject for m in marks if m.subject),
    )


async def cards(
    uow: UowFactory, user_id: UserId, *, now: datetime, blocked: frozenset[UUID] = frozenset()
) -> list[Card]:
    """The user's active spaces for a suggestion to look at, newest first, without those they
    said no to. A space that tracks the body is left out without Health consent."""
    rows = [
        r
        for r in await space_cases.list_spaces(uow(), user_id, now=now)
        if r.space.status is SpaceStatus.ACTIVE and r.space.id not in blocked
    ][:MAX_CARDS]
    if not rows:
        return []
    work = cast(SpaceUnitOfWork, uow())
    found: list[Card] = []
    async with work:
        for r in rows:
            items = await work.spaces.items(user_id, r.space.id)
            found.append(
                Card(
                    r.space.id,
                    r.space.title,
                    r.space.goal_date,
                    tuple((i.id, i.data) for i in items),
                    r.space.tracks_body,
                )
            )
    return found


async def just_paid(
    uow: UnitOfWork, user_id: UserId, amount: Decimal, *, now: datetime
) -> UUID | None:
    """The expense of exactly ``amount`` that the user's chat turn has just logged, if it did:
    what a cost they said they paid is linked to, so it counts once and as spent. None when no
    such expense was logged then; the cost is then only planned."""
    async with uow:
        page = await uow.ledger.list_transactions(
            user_id, LedgerQuery(direction=Direction.OUT, limit=PAID_LOOKED_AT)
        )
    found = [
        t for t in page.items if t.amount.amount == amount and now - t.created_at <= PAID_WITHIN
    ]
    return max(found, key=lambda t: t.created_at).id if found else None


async def settings(uow: UowFactory, user: User, *, now: datetime) -> Switch:
    state = await read_state(uow(), user, now=now)
    return Switch(state.enabled, len(state.never_spaces) + len(state.quiet_subjects))


# --- writing ----------------------------------------------------------------------------------


async def record_shown(uow: UnitOfWork, user_id: UserId, *, now: datetime) -> None:
    """A suggestion was shown: counts toward the day's two."""
    work = _work(uow)
    async with work:
        await work.space_suggestions.add(Mark(uuid4(), user_id, SHOWN, now))
        await work.space_suggestions.prune(user_id, now - SHOWN_KEPT)
        await work.commit()


async def never_spaces(
    uow: UnitOfWork, user_id: UserId, space_ids: list[UUID], *, now: datetime
) -> None:
    """ "Don't suggest this" for these spaces: nothing is filed into them or asked about them
    until the user resets it. A space that is not the user's is NotFound."""
    work = _work(uow)
    async with work:
        for space_id in space_ids:
            if await cast(SpaceUnitOfWork, work).spaces.get(user_id, SpaceId(space_id)) is None:
                raise NotFound("That space was not found.")
        for space_id in space_ids:
            await work.space_suggestions.add(Mark(uuid4(), user_id, NEVER, now, space_id=space_id))
        await work.commit()


async def never_subject(uow: UnitOfWork, user_id: UserId, subject: str, *, now: datetime) -> None:
    """ "Don't suggest this" for an offer: that subject until the user resets it."""
    work = _work(uow)
    async with work:
        mark = Mark(uuid4(), user_id, NEVER, now, subject=subject[:MAX_SUBJECT])
        await work.space_suggestions.add(mark)
        await work.commit()


async def not_now(uow: UnitOfWork, user_id: UserId, subject: str, *, now: datetime) -> None:
    """ "Not now" on an offer: that subject is quiet for 14 days."""
    work = _work(uow)
    async with work:
        until = now + timedelta(days=NOT_NOW_DAYS)
        mark = Mark(uuid4(), user_id, NOT_NOW, now, subject=subject[:MAX_SUBJECT], until=until)
        await work.space_suggestions.add(mark)
        await work.commit()


async def set_enabled(uow: UowFactory, user: User, enabled: bool, *, now: datetime) -> Switch:
    """The user's own switch. Off: no suggestion is made and no model call for one."""
    work = _work(uow())
    async with work:
        if enabled:
            await work.space_suggestions.remove(user.id, [OFF])
        else:
            await work.space_suggestions.add(Mark(uuid4(), user.id, OFF, now))
        await work.commit()
    return await settings(uow, user, now=now)


async def reset(uow: UowFactory, user: User, *, now: datetime) -> Switch:
    """ "Reset what I said no to": every "Don't suggest this" and "Not now" is forgotten. The
    on/off switch and the day's count stay as they are."""
    work = _work(uow())
    async with work:
        await work.space_suggestions.remove(user.id, [NEVER, NOT_NOW])
        await work.commit()
    return await settings(uow, user, now=now)
