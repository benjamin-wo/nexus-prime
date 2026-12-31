"""Undo of "the user's latest change" when that was a change to a space (ADR 0009).

A reply can change several things, and Undo takes them back together: the changes to one space
made within ``SAME_REPLY`` of each other, one after the other. Making the space is always on
its own (undoing it asks that nothing was added since). When the same reply logged an expense
and put it in the space ("bought pork, 221"), the expense is taken back too, in the same
transaction, so either all of it is undone or none.

Only changes that can still be undone count: not one already used, not one older than the 24
hours an Undo token works. Whether a change can be put back is decided when it is tried, and a
change that cannot be refuses with its reason and changes nothing, not even something older.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, cast

from nexus.application import spaces as space_cases
from nexus.application import transactions as tx_cases
from nexus.application.feature_ports import FeatureUnitOfWork
from nexus.application.features import SPACES
from nexus.application.space_ports import ChangeRecord, SpaceUnitOfWork
from nexus.application.space_undo import NOTHING_UNDONE
from nexus.domain.errors import Conflict
from nexus.domain.ledger import Revision, RevisionKind, UserId

SAME_REPLY = timedelta(seconds=30)  # the longest gap between two changes of one reply
NAMES = ("label", "title", "name")  # what an item is called, whichever kind it is


@dataclass(frozen=True, slots=True)
class SpaceUndo:
    """Space changes undone, and the expense logged and linked in the same reply, if any."""

    title: str  # the space's name
    labels: tuple[str, ...]  # what was undone, oldest first: "adding the task"
    removed: bool  # the change was making the space, which is gone now
    expense: tx_cases.UndoResult | None
    tools: tuple[str, ...]  # the tools that made them, for counting mistakes

    def message(self) -> str:
        """For the reply: what was undone, in which space, and the expense that went with it."""
        if self.removed:
            text = f"Undone: the space “{self.title}” is gone."
        else:
            text = f"Undone in “{self.title}”: {'; '.join(self.labels)}."
        if self.expense is not None:
            tx = self.expense.transaction
            what = f"{tx.amount} {tx.counterparty}" if tx.counterparty else str(tx.amount)
            text += f" The expense it was logged with is undone too: {what}."
        return text


async def newest_group(work: SpaceUnitOfWork, actor: UserId, now: datetime) -> list[ChangeRecord]:
    """The newest changes to spaces that can still be undone and went together, newest first;
    empty when there are none, or the user does not have spaces."""
    if not await cast(FeatureUnitOfWork, work).features.get(actor, SPACES):
        return []
    found = await work.space_changes.open_since(actor, now - space_cases.UNDO_WINDOW)
    if not found:
        return []
    group = [found[0]]
    for older in found[1:]:
        if (
            _is_creation(group[0])
            or _is_creation(older)
            or older.space_id != group[0].space_id
            or group[-1].created_at - older.created_at > SAME_REPLY
        ):
            break
        group.append(older)
    return group


def _is_creation(record: ChangeRecord) -> bool:
    return (record.undo or {}).get("kind") == "created"


def _items(record: ChangeRecord) -> list[dict[str, Any]]:
    """The items a change added, edited or removed, as JSON."""
    recipe: dict[str, Any] = record.undo or {}
    if recipe.get("kind") == "edited":
        return [recipe["after"]]
    return [i["data"] for i in recipe.get("items", ())]


def _linked(record: ChangeRecord) -> list[str]:
    """The transactions a change put in a space."""
    if (record.undo or {}).get("kind") not in ("added", "edited"):
        return []
    return [str(d["transaction_id"]) for d in _items(record) if d.get("transaction_id")]


def _what(record: ChangeRecord) -> str:
    """What the change did, naming the item it did it to: "adding the cost “Pork”"."""
    said = record.label.removeprefix("Undo ")
    names = [str(d[k])[:40] for d in _items(record) for k in NAMES if d.get(k)]
    return f"{said} “{names[0]}”" if names and " and " not in said else said


def paired(group: list[ChangeRecord], revision: Revision) -> bool:
    """Whether the newest ledger write is the expense the group linked into the space, logged
    in the same reply."""
    if revision.kind is not RevisionKind.CREATE:
        return False
    if str(revision.transaction_id) not in {t for r in group for t in _linked(r)}:
        return False
    return group[-1].created_at - revision.created_at <= SAME_REPLY


def tool_of(record: ChangeRecord) -> str:
    """The tool a change most likely came from (for counting, so approximate)."""
    match (record.undo or {}).get("kind"):
        case "created":
            return "make_space"
        case "fields":
            return "update_space"
        case _:
            return "update_space_items"


async def undo_group(
    work: SpaceUnitOfWork,
    actor: UserId,
    group: list[ChangeRecord],
    revision: Revision | None,
    now: datetime,
) -> SpaceUndo:
    """Put the group back, and with it the expense when ``revision`` is that, inside the
    caller's transaction. ``Conflict`` with the reason, ending "Nothing was undone.", when any
    part cannot be."""
    space = await work.spaces.get(actor, group[0].space_id)
    title = space.title if space is not None else ""
    try:
        after = await space_cases.undo_tokens(work, actor, [str(r.id) for r in group], now)
    except Conflict as exc:
        text = str(exc)
        said = text if text.endswith(NOTHING_UNDONE) else f"{text} {NOTHING_UNDONE}"
        raise Conflict(said) from None
    expense = None
    if revision is not None and paired(group, revision):
        expense = await tx_cases.reverse_revision(work, actor, revision)
    labels = tuple(_what(r) for r in reversed(group))
    tools = tuple(dict.fromkeys(map(tool_of, group)))
    return SpaceUndo(title, labels, after is None, expense, tools)
