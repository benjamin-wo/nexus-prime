"""What a draft had to leave out because a new space starts with at most ``MAX_ITEMS`` items
(space_composer.py), kept so the preview can say so instead of dropping it quietly.

The model may send a longer list, be told the most there is and send a shorter one, or never
shorten it at all. ``Longest`` keeps the longest answer it saw; what that answer held and the
accepted draft does not is what was cut. No I/O.
"""

from collections import Counter
from collections.abc import Sequence
from typing import Protocol

from nexus.domain.blocks import ItemKind

Cut = tuple[ItemKind, str]  # what was left out: its kind and its title


class Titled(Protocol):
    @property
    def kind(self) -> ItemKind: ...

    @property
    def title(self) -> str: ...


class Longest:
    """The longest answer's items, if it went over ``cap``; nothing otherwise."""

    def __init__(self, cap: int) -> None:
        self._cap = cap
        self._items: Sequence[Titled] = ()

    def see(self, items: Sequence[Titled]) -> None:
        if len(items) > max(self._cap, len(self._items)):
            self._items = items

    def left_out(self, result: object) -> tuple[Cut, ...]:
        """The items of the longest answer that the accepted ``result`` does not hold, in its
        order. Only a draft has items: any other result leaves nothing out."""
        kept: Sequence[Titled] = getattr(result, "items", ())
        have = Counter((i.kind, i.title) for i in kept)
        cut: list[Cut] = []
        for item in self._items:
            key = (item.kind, item.title)
            if have[key] > 0:
                have[key] -= 1
            else:
                cut.append(key)
        return tuple(cut)
