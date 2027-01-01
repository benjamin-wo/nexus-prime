"""Which turns need no shared Undo because their entry cards have one (ADR 0005).

A logged expense comes with a ``finance.entry`` card on the web, and the card's Undo removes
that entry (the transactions API the web already uses). The shared Undo under Prime's line (it names
the changes the reply made: ``application.undo_scope``) would be a second one, so it is left
off exactly when the cards cover every write of the turn. Telegram has no cards and keeps it.
It is shown only when the turn really made ledger or itinerary changes (the service checks);
a write with no Undo of its own to show, like a budget, offers none.
"""

from collections.abc import Iterable
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from nexus.agent.graph import OWN_UNDO, REF, WROTE
from nexus.agent.views import ViewKind, ViewRef, surfaced
from nexus.domain.chat import channel_of


def _entry_cards_cover_writes(new: list[BaseMessage], shown: tuple[ViewRef, ...]) -> bool:
    """Whether every write of this web turn is an entry logged with its own card: one card
    for each write, and no write of another kind."""
    web = any(
        isinstance(m, HumanMessage) and channel_of(str(m.additional_kwargs.get(REF) or "")) == "web"
        for m in new
    )
    written = [
        m
        for m in new
        if isinstance(m, ToolMessage)
        and m.additional_kwargs.get(WROTE)
        and not m.additional_kwargs.get(OWN_UNDO)
    ]
    cards = sum(1 for v in shown if v.kind is ViewKind.ENTRY)
    return (
        web
        and cards > 0
        and len(written) == cards
        and all(surfaced(str(m.name)) is ViewKind.ENTRY for m in written)
    )


def entry_logged(replies: Iterable[Any]) -> bool:
    """Whether a reply carries a logged entry's card (a change, though it has no shared Undo)."""
    return any(v.kind is ViewKind.ENTRY for r in replies for v in r.views)


def needs_shared_undo(new: list[BaseMessage], shown: tuple[ViewRef, ...]) -> bool:
    """Whether the turn may get the shared Undo, which reverses its money and trip changes: not
    when its only writes have an Undo of their own (a meal, or an entry's card)."""
    wrote = any(
        isinstance(m, AIMessage | ToolMessage)
        and m.additional_kwargs.get(WROTE)
        and not m.additional_kwargs.get(OWN_UNDO)
        for m in new
    )
    return wrote and not _entry_cards_cover_writes(new, shown)
