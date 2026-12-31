"""Undo: reverses whichever of the user's last three kinds of change is newest, a ledger
write, a change to a trip's itinerary made from chat, or a change to a space; or, from the
Undo button under one reply, exactly the changes that reply made (``undo_scope``).

Repeated Undo walks further back, mixing all three by time. An itinerary change is undone
with the rest of its batch (everything one chat message changed); changes to a space made in
one reply likewise, with the expense that reply logged into it (``undo_spaces``). When the
newest change cannot be undone, nothing is, and it says why: an older one is never taken
instead. An undo is not itself undoable.
"""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import cast
from uuid import UUID

from nexus.application import mistakes, undo_spaces
from nexus.application import transactions as tx_cases
from nexus.application.clock import utcnow
from nexus.application.ports import UnitOfWork
from nexus.application.space_ports import SpaceUnitOfWork
from nexus.application.undo_ports import UndoUnitOfWork
from nexus.application.undo_scope import Scope
from nexus.application.undo_spaces import SpaceUndo as SpaceUndo
from nexus.domain.errors import Conflict, NexusError, NothingToUndo
from nexus.domain.ledger import UserId
from nexus.domain.trip_changes import ChangeKind, TripChange, from_snapshot, title_of


@dataclass(frozen=True, slots=True)
class Reverted:
    """One itinerary change, undone or (with ``skipped``) not."""

    kind: ChangeKind
    title: str
    trip: str  # the trip's name, "" when it can't be reached any more
    skipped: str | None = None  # why it couldn't be undone, like "it was removed since"


@dataclass(frozen=True, slots=True)
class TripUndo:
    """An itinerary batch undone, newest change first."""

    items: list[Reverted]

    def message(self) -> str:
        """For the reply: "Undone: A and B off the Spain trip, C back on.", plus what
        couldn't be undone. Oldest change first, as the user made them."""
        oldest_first = list(reversed(self.items))
        done = [i for i in oldest_first if i.skipped is None]
        sentences: list[str] = []
        for trip in dict.fromkeys(i.trip for i in done):
            here = [i for i in done if i.trip == trip]
            parts: list[tuple[ChangeKind, str]] = []
            for kind, tail in (
                (ChangeKind.ADD, "off"),
                (ChangeKind.REMOVE, "back on"),
                (ChangeKind.CHANGE, "back as it was"),
            ):
                titles = [i.title for i in here if i.kind is kind]
                if titles:
                    parts.append((kind, f"{_and(titles)} {tail}"))
            where = f"the {trip} trip" if trip else "the trip"
            # The trip is named once, with the first part.
            first_kind, first = parts[0]
            parts[0] = (
                first_kind,
                f"{first} {'on ' if first_kind is ChangeKind.CHANGE else ''}{where}",
            )
            sentences.append(", ".join(text for _, text in parts))
        text = "Undone: " + "; ".join(sentences) + "." if sentences else "Nothing was undone."
        stuck = dict.fromkeys(f"{i.title} ({i.skipped})" for i in oldest_first if i.skipped)
        if stuck:
            text += " Couldn't undo " + "; ".join(stuck) + "."
        return text


def _and(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def said(exc: NexusError) -> str:
    """An error as a sentence for the user, which keeps the capitals and full stops it has."""
    text = str(exc).rstrip(".")
    return text[:1].upper() + text[1:] + "."


async def undo_latest(
    uow: UnitOfWork, actor: UserId, *, now: datetime | None = None
) -> tx_cases.UndoResult | TripUndo | SpaceUndo:
    """Reverses this user's newest change that hasn't been undone, whichever kind. At the same
    instant a change to a space counts as newer than an itinerary change, and that as newer
    than a ledger write. ``now`` is the chat's own clock, which the 24 hours of a space's Undo
    are counted from."""
    now = now or utcnow()
    async with uow:
        revision = await uow.ledger.latest_open_revision(actor)
        change = await uow.trips.latest_open_change(actor)
        work = cast(SpaceUnitOfWork, uow)
        group = await undo_spaces.newest_group(work, actor, now)
        stamps = [c.created_at for c in (revision, change) if c is not None]
        result: tx_cases.UndoResult | TripUndo | SpaceUndo
        if group and (not stamps or group[0].created_at >= max(stamps)):
            result = await undo_spaces.undo_group(work, actor, group, revision, now)
            changed_at = group[0].created_at
        elif change is not None and (revision is None or change.created_at >= revision.created_at):
            result = await _undo_batch(uow, actor, change)
            changed_at = change.created_at
        elif revision is not None:
            result = await tx_cases.reverse_revision(uow, actor, revision)
            changed_at = revision.created_at
        else:
            raise NothingToUndo("there is nothing to undo")
        await uow.commit()
    _record(result, changed_at)
    return result


type Undone = tx_cases.UndoResult | TripUndo | SpaceUndo

ALREADY = "that is already undone"
MOVED_ON = (
    "that was changed again since, so it can't be undone from here. Nothing was changed. "
    "Say what you want changed instead"
)


async def open_scope(
    uow: UnitOfWork, actor: UserId, revisions: list[int], batch: UUID | None
) -> Scope | None:
    """The scope of an Undo for what a reply made: only what is there to undo still, None
    when that is nothing."""
    async with uow:
        work = cast(UndoUnitOfWork, uow)
        found = await work.undo_log.open_revisions(actor, revisions) if revisions else []
        batched = bool(batch is not None and await uow.trips.open_batch(actor, batch))
    if not found and not batched:
        return None
    return Scope(tuple(sorted(r.id for r in found)), batch if batched else None)


async def undo_scope(
    uow: UnitOfWork, actor: UserId, scope: Scope, *, now: datetime | None = None
) -> list[Undone]:
    """Reverses exactly the changes ``scope`` names, newest first, all or none. ``NothingToUndo``
    when they are undone already (a second tap), ``Conflict`` when any of them was changed again
    by something else since (an older reply's Undo never takes back a newer change), or cannot be
    put back; nothing is changed then."""
    now = now or utcnow()
    done: list[tuple[Undone, datetime]] = []
    async with uow:
        work = cast(UndoUnitOfWork, uow)
        revisions = await work.undo_log.open_revisions(actor, scope.revisions)
        changes = await uow.trips.open_batch(actor, scope.batch) if scope.batch else []
        if not revisions and not changes:
            raise NothingToUndo(ALREADY)
        for r in revisions:
            if await work.undo_log.edited_since(actor, r, scope.revisions):
                raise Conflict(MOVED_ON)
        for c in changes:
            if await work.undo_log.trip_changed_since(actor, c):
                raise Conflict(MOVED_ON)
        space_work = cast(SpaceUnitOfWork, uow)
        group = await undo_spaces.newest_group(space_work, actor, now) if revisions else []
        for revision in revisions:
            if group and undo_spaces.paired(group, revision):
                # Logged with a space's item in the same reply: they go back together.
                done.append(
                    (
                        await undo_spaces.undo_group(space_work, actor, group, revision, now),
                        group[0].created_at,
                    )
                )
                group = []
            else:
                done.append(
                    (await tx_cases.reverse_revision(uow, actor, revision), revision.created_at)
                )
        if changes:
            done.append((await _undo_batch(uow, actor, changes[0]), changes[0].created_at))
        await uow.commit()
    for result, changed_at in done:
        _record(result, changed_at)
    return [result for result, _ in done]


def _record(result: tx_cases.UndoResult | TripUndo | SpaceUndo, changed_at: datetime) -> None:
    """An Undo is a sign the change was wrong: which tool's, and how long after."""
    if isinstance(result, TripUndo):
        done = {mistakes.TRIP_TOOLS[i.kind] for i in result.items if i.skipped is None}
        if done:
            mistakes.undo(sorted(done), changed_at)
    elif isinstance(result, SpaceUndo):
        mistakes.undo(list(result.tools), changed_at)
    else:
        tx = result.transaction
        mistakes.undo([mistakes.revision_tool(result.undone, tx.direction)], changed_at)


async def _undo_batch(uow: UnitOfWork, actor: UserId, newest: TripChange) -> TripUndo:
    batch = [newest] if newest.batch is None else await uow.trips.open_batch(actor, newest.batch)
    items = [await _revert(uow, actor, change) for change in batch]
    await uow.trips.mark_changes_undone(actor, [c.id for c in batch], utcnow())
    return TripUndo(items)


async def _revert(uow: UnitOfWork, actor: UserId, change: TripChange) -> Reverted:
    """Puts one entry back as it was. Run as the trip's owner, whose itinerary it is;
    skipped, with the reason, when that is no longer possible."""
    title = title_of(change)
    access = await uow.trips.trip_access(actor, change.trip_id)
    if access is None:
        return Reverted(change.kind, title, "", "you're no longer on that trip")
    owner = access.owner_id
    trip = await uow.trips.get_trip(owner, change.trip_id)
    where = trip.destination if trip else ""

    def skip(why: str) -> Reverted:
        return Reverted(change.kind, title, where, why)

    current = await uow.trips.get_booking(owner, change.booking_id)
    if change.kind is ChangeKind.ADD:
        if current is None:
            return skip("it was removed since")
        await uow.trips.delete_booking(owner, change.booking_id)
    elif change.kind is ChangeKind.REMOVE:
        if current is not None:
            return skip("it's back already")
        before = from_snapshot(change.before) if change.before else None
        if before is None:
            return skip("what it was is lost")
        before = replace(before, user_id=owner)
        if (
            before.transaction_id
            and await uow.ledger.get_transaction(owner, before.transaction_id) is None
        ):
            before = replace(before, transaction_id=None)
        if not await uow.trips.insert_booking(before):
            return skip("that email's booking is saved already")
    else:
        if current is None:
            return skip("it was removed since")
        before = from_snapshot(change.before) if change.before else None
        if before is None:
            return skip("what it was is lost")
        await uow.trips.update_booking(replace(current, draft=before.draft, cost=before.cost))
    return Reverted(change.kind, title, where)
