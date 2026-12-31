"""Which changes one reply made, so that its Undo reverses exactly those.

The Undo under a reply names the changes that reply made (ledger revisions, and the itinerary
batch of the message) in its button, so tapping it never takes back anything another reply, a
job or the web app did. While a turn runs, ``recording`` collects the ledger revisions made in
it (``revision_made``, called where a revision is stored); jobs and web requests run in their
own context, so theirs are never in the list.

The button data is ``act:undo:`` and then the token, which has to fit Telegram's 64 bytes:
``r`` and the revision ids (runs as ``120-122``, separated by commas), then ``b`` and the
batch's id without dashes, joined by ``:``. A reply that changed more than fits shows no Undo.
"""

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from uuid import UUID

PREFIX = "act:undo:"
MAX_DATA = 64  # bytes, Telegram's limit on a button's data

_made: ContextVar[list[int] | None] = ContextVar("revisions_made", default=None)


@contextmanager
def recording() -> Iterator[list[int]]:
    """Collect the ids of the ledger revisions made, in this context, while it is open."""
    ids: list[int] = []
    reset = _made.set(ids)
    try:
        yield ids
    finally:
        _made.reset(reset)


def revision_made(revision_id: int) -> None:
    """A revision was stored (a no-op outside ``recording``)."""
    ids = _made.get()
    if ids is not None:
        ids.append(revision_id)


@dataclass(frozen=True, slots=True)
class Scope:
    """The changes one Undo button is for."""

    revisions: tuple[int, ...] = ()
    batch: UUID | None = None

    def data(self) -> str | None:
        """The button's data, or None when it would not fit."""
        parts = []
        if self.revisions:
            parts.append("r" + _runs(self.revisions))
        if self.batch is not None:
            parts.append("b" + self.batch.hex)
        data = PREFIX + ":".join(parts)
        return data if parts and len(data.encode()) <= MAX_DATA else None

    @classmethod
    def parse(cls, data: str) -> "Scope | None":
        """The scope a button's data names; None when it names none."""
        if not data.startswith(PREFIX):
            return None
        revisions: tuple[int, ...] = ()
        batch: UUID | None = None
        try:
            for part in data.removeprefix(PREFIX).split(":"):
                if part.startswith("r") and not revisions:
                    revisions = _unruns(part[1:])
                elif part.startswith("b") and batch is None:
                    batch = UUID(part[1:])
                else:
                    return None
        except ValueError:
            return None
        return cls(revisions, batch) if revisions or batch is not None else None


def _runs(ids: Iterable[int]) -> str:
    """Sorted ids with consecutive ones as ranges: ``120-122,125``."""
    ordered = sorted(set(ids))
    out: list[str] = []
    start = last = ordered[0]
    for n in [*ordered[1:], None]:
        if n is not None and n == last + 1:
            last = n
            continue
        out.append(str(start) if start == last else f"{start}-{last}")
        if n is not None:
            start = last = n
    return ",".join(out)


def _unruns(text: str) -> tuple[int, ...]:
    ids: set[int] = set()
    for piece in text.split(","):
        low, dash, high = piece.partition("-")
        first = int(low)
        last = int(high) if dash else first
        if last < first or last - first > 1000:
            raise ValueError("not a run of ids")
        ids.update(range(first, last + 1))
    return tuple(sorted(ids))
