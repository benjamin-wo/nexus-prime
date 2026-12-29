"""The seam for what the chat's suggestions remember (ADR 0009, plan Phase 4).

Kept apart from ``ports.py`` (at its size limit, tests/unit/test_module_size.py): the unit of
work the app uses (``SqlUnitOfWork``) has a ``space_suggestions`` repository, and
``SuggestionUnitOfWork`` names it for the code that needs it. A row holds a kind, a space or a
short normalised subject key, and dates. Never a message, a figure or a name the user wrote.
"""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID

from nexus.application.ports import UnitOfWork
from nexus.domain.ledger import UserId

SHOWN = "shown"  # a suggestion was shown (for the limit a day)
NEVER = "never"  # "Don't suggest this": until the user resets it
NOT_NOW = "not_now"  # "Not now" on an offer: quiet until ``until``
OFF = "off"  # the user's own switch, one row


@dataclass(frozen=True, slots=True)
class Mark:
    id: UUID
    user_id: UserId
    kind: str
    created_at: datetime
    space_id: UUID | None = None
    subject: str | None = None
    until: datetime | None = None


class SuggestionRepository(Protocol):
    async def add(self, mark: Mark) -> None:
        """Store a row. A second ``never`` or ``not_now`` for the same space or subject, and a
        second ``off``, is ignored (the first stands, ``not_now`` taking the later ``until``)."""
        ...

    async def live(self, user_id: UserId, now: datetime) -> list[Mark]:
        """The user's ``never``, ``not_now`` (not yet over) and ``off`` rows."""
        ...

    async def shown_since(self, user_id: UserId, since: datetime) -> int:
        """How many suggestions were shown at or after ``since``."""
        ...

    async def remove(self, user_id: UserId, kinds: Collection[str]) -> int:
        """Delete the user's rows of these kinds; how many went."""
        ...

    async def prune(self, user_id: UserId, before: datetime) -> None:
        """Forget ``shown`` rows made before ``before`` and ``not_now`` rows that are over."""
        ...


class SuggestionUnitOfWork(UnitOfWork, Protocol):
    @property
    def space_suggestions(self) -> SuggestionRepository: ...
