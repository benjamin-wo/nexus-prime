"""The seam for what an Undo button needs to look up (apart from ``ports.py``, at its size
limit, tests/unit/test_module_size.py): ``SqlUnitOfWork`` has an ``undo_log`` repository, and
``UndoUnitOfWork`` names it for the code that needs it."""

from collections.abc import Sequence
from typing import Protocol

from nexus.application.ports import UnitOfWork
from nexus.domain.ledger import Revision, UserId
from nexus.domain.trip_changes import TripChange


class UndoLog(Protocol):
    async def open_revisions(self, user_id: UserId, ids: Sequence[int]) -> list[Revision]:
        """The user's ledger revisions among ``ids`` not undone yet, newest first, locked."""
        ...

    async def edited_since(
        self, user_id: UserId, revision: Revision, ignoring: Sequence[int]
    ) -> bool:
        """Whether another change (not one of ``ignoring``) was made to the same transaction
        after ``revision`` and not undone: undoing ``revision`` then would take that too."""
        ...

    async def trip_changed_since(self, user_id: UserId, change: TripChange) -> bool:
        """Whether another message changed the same itinerary entry after ``change`` (and was
        not undone)."""
        ...


class UndoUnitOfWork(UnitOfWork, Protocol):
    @property
    def undo_log(self) -> UndoLog: ...
