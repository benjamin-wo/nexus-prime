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
from typing import Protocol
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

    async def add_item(self, user_id: UserId, item: Item) -> Item:
        """Store a new item at the end; the item as stored (its position is the next free one).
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


class SpaceUnitOfWork(UnitOfWork, Protocol):
    @property
    def spaces(self) -> SpaceRepository: ...
