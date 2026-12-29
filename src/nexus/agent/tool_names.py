"""Telling the model which tool it meant, when it asks for one that isn't there."""

import difflib
import re
from collections.abc import Iterable

# Suffixes models tack onto a tool name they made up ("log_expense_placeholder").
_JUNK_SUFFIX = re.compile(r"(?:_(?:placeholder|stub|dummy|fake|mock|example|todo|tbd|tool|func))+$")


def closest(name: str, offered: Iterable[str]) -> list[str]:
    """Up to 3 of the offered tools closest to a name the model typed."""
    return difflib.get_close_matches(_JUNK_SUFFIX.sub("", name.lower()), sorted(offered), n=3)


def unknown_tool(name: str, offered: Iterable[str]) -> str:
    """The error for a tool that isn't there, naming up to 3 of the offered tools closest to
    what the model typed, so it can pick the real one instead of giving up."""
    text = f"Error: there is no tool called {name!r}."
    close = closest(name, offered)
    return f"{text} Did you mean {', '.join(close)}?" if close else text
