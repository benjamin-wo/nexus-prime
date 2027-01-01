"""A long answer as several Telegram messages, cut where a person would.

Telegram refuses more than 4096 characters in a message (counted in UTF-16 units, which is
how an emoji costs two). The text is cut at a blank line when it can be, else at a line end,
a sentence end or a space, so a word or a link is never cut in two; only a single run longer
than a message with none of these is cut hard, and then never inside a joined emoji or between a
letter and its accent. Nothing is dropped: what the cuts leave out is blank space.
"""

import re
import unicodedata

LIMIT = 4096
# A cut this early leaves a stub of a message: try the next kind of boundary instead.
MIN_SHARE = 4

_SENTENCE_END = re.compile("[.!?\u2026\u3002\uff01\uff1f](?=\\s)")
_JOINERS = {"\u200d", "\ufe0f", "\ufe0e"}


def _units(char: str) -> int:
    return 2 if ord(char) > 0xFFFF else 1


def _window(text: str, limit: int) -> int:
    """How many characters of ``text`` fit in ``limit`` UTF-16 units."""
    used = 0
    for index, char in enumerate(text):
        used += _units(char)
        if used > limit:
            return index
    return len(text)


def _glued(before: str, after: str) -> bool:
    """Whether a cut between these two characters would split one visible character."""
    return (
        after in _JOINERS
        or before == "\u200d"
        or unicodedata.category(after) in ("Mn", "Me")
        or 0x1F3FB <= ord(after) <= 0x1F3FF  # a skin tone
    )


def _boundary(text: str, window: int) -> int | None:
    """The best place to cut ``text[:window]``: the latest blank line, line end, sentence end or
    space that leaves at least a quarter of the window; None when there is none."""
    floor = window // MIN_SHARE
    head = text[:window]
    sentence_ends = [m.end() for m in _SENTENCE_END.finditer(head)]
    for at in (
        head.rfind("\n\n"),
        head.rfind("\n"),
        max(sentence_ends, default=-1),
        max(head.rfind(" "), head.rfind("\t")),
    ):
        if at > floor:
            return at
    return None


def _hard(text: str, window: int) -> int:
    """A cut inside a run with no boundary: as far as fits, but not through one character."""
    at = window
    while at > 1 and _glued(text[at - 1], text[at]):
        at -= 1
    return at if at > 1 else window


def split_text(text: str, limit: int = LIMIT) -> list[str]:
    """``text`` as messages of at most ``limit`` UTF-16 units, in order. One message when it
    fits (even an empty one)."""
    parts: list[str] = []
    rest = text
    while sum(_units(c) for c in rest) > limit:
        window = _window(rest, limit)
        at = _boundary(rest, window)
        cut = at if at is not None else _hard(rest, window)
        head = rest[:cut].rstrip()
        parts.append(head if head else rest[:cut])
        rest = rest[cut:].lstrip()
    parts.append(rest)
    return parts
