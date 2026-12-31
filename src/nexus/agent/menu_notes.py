"""The note a reply ends with when chat turned a menu section on for the user."""

from langchain_core.messages import BaseMessage, ToolMessage

from nexus.agent.graph import MENU_ADDED
from nexus.domain.ledger import MenuSection

# Added to the reply, once, when chat used Invest or Travel for a user who had neither decided
# nor seen it in the menu: it is shown from now on.
MENU_NOTES = {
    MenuSection.INVEST: "I've added Invest to your menu.",
    MenuSection.TRAVEL: "I've added Travel to your menu.",
    MenuSection.HEALTH: "I've added Health to your menu.",
}


def menu_added(new: list[BaseMessage]) -> list[str]:
    """The note for each menu section this turn's tools turned on, in the order they were."""
    sections: list[MenuSection] = []
    for m in new:
        if isinstance(m, ToolMessage) and (value := m.additional_kwargs.get(MENU_ADDED)):
            section = MenuSection(value)
            if section not in sections:
                sections.append(section)
    return [MENU_NOTES[s] for s in sections]


def with_notes(text: str, notes: list[str]) -> str:
    """``text`` with the menu notes as a short paragraph at its end."""
    return f"{text}\n\n" + "\n".join(notes) if notes else text
