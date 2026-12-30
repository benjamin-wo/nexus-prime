"""What one turn of the agent is and did: its id, and what its tools wrote, in words the user
may read.

A turn is everything after the user's latest message, up to the reply.
"""

import re
from collections.abc import Iterable, Mapping, MutableMapping, Sequence
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from langchain_core.messages import BaseMessage, HumanMessage, ToolMessage

from nexus.agent import open_page
from nexus.application.features import SPACES
from nexus.application.page_context import Kind
from nexus.infra.llm.factory import text_of

# On a tool result: whether the call changed anything.
WROTE = "nexus_wrote"
# On a tool result whose text is also for the model: the part that is for the user.
SAID = "nexus_said"

_ID = re.compile(r"\s*\[id [0-9a-f-]{36}\]")


def strip_ids(text: str) -> str:
    """Drop transaction ids, and the ** bold markers that plain-text chats would show."""
    return _ID.sub("", text).replace("**", "")


def turn_batch(messages: Sequence[BaseMessage]) -> UUID:
    """Stands for the turn: derived from the id of the user's latest message, which the
    state gives every message and keeps across the agent's steps and a pause to confirm."""
    human = next((m for m in reversed(messages) if isinstance(m, HumanMessage)), None)
    if human is None or not human.id:
        return uuid4()
    return uuid5(NAMESPACE_URL, f"nexus-turn:{human.id}")


def said_of(message: ToolMessage) -> str:
    """The words of a tool's answer that the user may read: those it marked as theirs, else
    all of it (a tool whose answer holds nothing for the model alone sets nothing)."""
    return str(message.additional_kwargs.get(SAID) or text_of(message.content))


def done_this_turn(messages: Sequence[BaseMessage]) -> str:
    """What the tools wrote since the user's latest message, in their own words, for a
    turn that is cut short."""
    turn: list[BaseMessage] = []
    for message in reversed(messages):
        if isinstance(message, HumanMessage):
            break
        turn.append(message)
    lines = [
        strip_ids(said_of(m)).strip()
        for m in reversed(turn)
        if isinstance(m, ToolMessage) and m.additional_kwargs.get(WROTE)
    ]
    return " ".join(
        line if line.endswith((".", "!", "?")) else f"{line}." for line in lines if line
    )


def skills_in_use(messages: Sequence[BaseMessage], loaded: Iterable[str]) -> set[str]:
    """The skills whose tools the model is offered: those it loaded, and the spaces skill
    besides while a space's page is open (a page only a user who has spaces can have open), so
    a user working in a space does not lose its tools when the skill lapses."""
    page = open_page.of(messages)
    return {*loaded, *([SPACES] if page is not None and page.kind is Kind.SPACE else [])}


def renew(
    loaded: MutableMapping[str, int],
    tool: str,
    skill_tools: Mapping[str, Sequence[str]] | None,
    turns: int,
) -> None:
    """A loaded spaces skill whose tool has just been used starts its turns again, so a chat
    with no page (Telegram) keeps its tools for as long as they are used. Other skills lapse
    as they always did."""
    if SPACES in loaded and tool in (skill_tools or {}).get(SPACES, ()):
        loaded[SPACES] = turns
