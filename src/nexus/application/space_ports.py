"""The seam for spaces (ADR 0009, plan step 3.2).

Kept apart from ``ports.py`` (at its size limit, tests/unit/test_module_size.py): the unit of
work the app uses (``SqlUnitOfWork``) is to have a ``spaces`` repository, and
``SpaceUnitOfWork`` names it for the code that needs it. Every method takes the user and returns
only that user's rows; another user's space reads as absent, never as forbidden.

What the repository holds to, whatever the caller did: at most 20 active spaces per user and 200
items per space (``Conflict``), a result only for a measure of its own space, a cost linked only
to the same user's own ledger transaction (money out, not deleted) and once per space, and a
change that names the version it was made against. The domain rules that need no database
(units, currencies, kinds) are ``nexus.domain.spaces``.
"""

from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from nexus.application.ports import UnitOfWork
from nexus.domain.ledger import UserId
from nexus.domain.money import Money
from nexus.domain.spaces import Item, ItemId, Space, SpaceId, SpaceStatus


class SpaceRepository(Protocol):
    async def create(self, space: Space) -> None:
        """Store a new space. ``Conflict`` if the user already has 20 active ones."""
        ...

    async def get(self, user_id: UserId, space_id: SpaceId, *, lock: bool = False) -> Space | None:
        """The user's space, or None. ``lock`` holds the row until the transaction ends, so a
        change that reads items then writes them is not interleaved with another."""
        ...

    async def list_for(self, user_id: UserId, status: SpaceStatus | None = None) -> list[Space]:
        """The user's spaces, most recently changed first; one status or all."""
        ...

    async def count_active(self, user_id: UserId) -> int: ...

    async def save(self, space: Space, *, expected_version: int) -> None:
        """Write a changed space (``space.version`` is ``expected_version + 1``). ``Conflict``
        if it changed since it was read, ``NotFound`` if it is gone, and ``Conflict`` for an
        archived space made active when the user has 20."""
        ...

    async def delete(self, user_id: UserId, space_id: SpaceId) -> bool:
        """Delete the space and its items. Ledger transactions it linked are kept."""
        ...

    async def items(self, user_id: UserId, space_id: SpaceId) -> list[Item]:
        """The space's items in the order it shows them."""
        ...

    async def add_item(self, user_id: UserId, item: Item, *, put_back: bool = False) -> Item:
        """Store a new item at the end; the item as stored (its position is the next free one,
        or with ``put_back``, for Undo, the one it had).
        ``Conflict`` past 200 items or for a transaction already linked in the space,
        ``InvalidInput`` for a result with no measure or a transaction that is not the user's
        own spending."""
        ...

    async def update_item(self, user_id: UserId, item: Item) -> None:
        """Replace an item's data. ``NotFound`` if it is gone."""
        ...

    async def remove_item(self, user_id: UserId, space_id: SpaceId, item_id: ItemId) -> set[ItemId]:
        """Delete an item and, for a measure, its results; the ids that went (empty if none)."""
        ...

    async def linked_amounts(
        self, user_id: UserId, transaction_ids: Collection[UUID]
    ) -> dict[UUID, Money]:
        """What each of the user's ledger transactions is, read now. A transaction that is
        deleted, or that is not theirs, is left out: the cost shows as removed."""
        ...

    async def linked_times(
        self, user_id: UserId, transaction_ids: Collection[UUID]
    ) -> dict[UUID, datetime]:
        """When each of the user's ledger transactions happened, for the same ones."""
        ...


@dataclass(frozen=True, slots=True)
class ChangeRecord:
    """What one change to a space left behind: the client's request id, the Undo token (``id``)
    and the recipe that restores exactly that change. ``undo`` is None when there is nothing to
    put back. The recipe holds copies of the user's own data, so it stays out of ``repr``."""

    id: UUID
    user_id: UserId
    space_id: SpaceId
    op_id: UUID
    label: str
    changed: tuple[UUID, ...]  # the items the change touched
    created_at: datetime
    undo: dict[str, Any] | None = field(default=None, repr=False)
    used_at: datetime | None = None


class SpaceChanges(Protocol):
    """The request ids and Undo recipes of a user's changes (``space_changes``, migration 0095)."""

    async def hold_op(self, user_id: UserId, op_id: UUID) -> None:
        """Hold this request id until the transaction ends, so the same request sent twice at
        the same moment is handled one after the other."""
        ...

    async def by_op(self, user_id: UserId, op_id: UUID) -> ChangeRecord | None: ...

    async def add(self, record: ChangeRecord) -> None:
        """Keep the change. Its time is moved just past the user's newest, when it is not
        already, so changes made at the same instant keep the order they were made in."""
        ...

    async def open_since(self, user_id: UserId, since: datetime) -> list[ChangeRecord]:
        """The user's changes made at or after ``since`` that still have something to undo and
        have not been undone, newest first."""
        ...

    async def get(self, user_id: UserId, token: UUID, *, lock: bool = False) -> ChangeRecord | None:
        """The user's own change by its Undo token; another user's reads as None."""
        ...

    async def mark_used(self, user_id: UserId, token: UUID, at: datetime) -> None: ...

    async def prune(self, user_id: UserId, before: datetime) -> None:
        """Forget the user's changes made before ``before``."""
        ...


class SpaceUnitOfWork(UnitOfWork, Protocol):
    @property
    def spaces(self) -> SpaceRepository: ...

    @property
    def space_changes(self) -> SpaceChanges: ...
