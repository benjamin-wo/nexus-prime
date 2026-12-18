"""Short handles for the pages a web search returned, so the chat can ask to read one.

The agent is never shown a search source's address, only a handle ("p7") listed beside
its title. Reading a page by handle can only open an address that really came back from a
search made for that user, and nothing the model writes can change which address that is.
Handles are kept in memory, for each user alone: the last few, for a day, for a bounded
number of users. A restart forgets them, and the agent searches again.
"""

import itertools
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from nexus.application.clock import utcnow
from nexus.domain.ledger import UserId

KEEP_FOR = timedelta(days=1)
PER_USER = 30
MAX_USERS = 2000


@dataclass(frozen=True, slots=True)
class HandledPage:
    url: str
    title: str


class _Mine:
    """One user's handles, oldest first."""

    def __init__(self) -> None:
        self.by_handle: OrderedDict[str, tuple[HandledPage, datetime]] = OrderedDict()
        self.by_url: dict[str, str] = {}

    def forget(self, handle: str) -> None:
        page, _ = self.by_handle.pop(handle)
        self.by_url.pop(page.url, None)


class PageHandles:
    def __init__(
        self,
        clock: Callable[[], datetime] = utcnow,
        *,
        per_user: int = PER_USER,
        max_users: int = MAX_USERS,
        keep_for: timedelta = KEEP_FOR,
    ) -> None:
        self._clock = clock
        self._per_user = per_user
        self._max_users = max_users
        self._keep_for = keep_for
        self._users: OrderedDict[UserId, _Mine] = OrderedDict()
        self._next = itertools.count(1)

    def add(self, user_id: UserId, pages: Sequence[tuple[str, str]]) -> list[str]:
        """A handle for each (url, title) page, for this user: the same one again for a
        page they already have, so repeated searches don't use up the list."""
        now = self._clock()
        mine = self._users.get(user_id)
        if mine is None:
            mine = self._users[user_id] = _Mine()
            while len(self._users) > self._max_users:
                self._users.popitem(last=False)
        self._users.move_to_end(user_id)
        handles: list[str] = []
        for url, title in pages:
            handle = mine.by_url.get(url)
            if handle is not None:
                mine.forget(handle)
            else:
                handle = f"p{next(self._next)}"
            mine.by_handle[handle] = (HandledPage(url, title), now)
            mine.by_url[url] = handle
            handles.append(handle)
        while len(mine.by_handle) > self._per_user:
            mine.forget(next(iter(mine.by_handle)))
        return handles

    def get(self, user_id: UserId, handle: str) -> HandledPage | None:
        """The page this user's handle stands for; None for a handle that is someone
        else's, never given, or older than a day."""
        mine = self._users.get(user_id)
        found = mine.by_handle.get(handle) if mine else None
        if mine is None or found is None:
            return None
        page, at = found
        if self._clock() - at > self._keep_for:
            mine.forget(handle)
            return None
        return page
