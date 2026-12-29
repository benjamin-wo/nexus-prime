"""Whether the text of this turn is the user's own words or somebody else's.

A message forwarded to Telegram arrives as ordinary text: nothing in the turn says it is not what
the user typed. The channel says so here, for the length of its call, and a feature that acts on
the user's own words (a space suggestion, ``agent.space_suggest_service``) stays out of it. A
context variable is copied into the tasks the turn starts, and is back to ``False`` after.
"""

import contextlib
from collections.abc import Iterator
from contextvars import ContextVar

_forwarded: ContextVar[bool] = ContextVar("nexus_forwarded_text", default=False)


@contextlib.contextmanager
def marked(is_forwarded: bool) -> Iterator[None]:
    """The text sent inside this block is forwarded, when ``is_forwarded``."""
    token = _forwarded.set(is_forwarded)
    try:
        yield
    finally:
        _forwarded.reset(token)


def is_forwarded() -> bool:
    return _forwarded.get()
