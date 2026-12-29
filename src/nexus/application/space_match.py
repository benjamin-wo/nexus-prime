"""Finding a similar space by plain text (ADR 0009): whole words, a rough root, no model."""

import re

STOP = frozenset(
    "a an and for the to of my me i in on at with is are be it this that our your new some "
    "plan planning make making create want need get getting about".split()
)
CLOSE = 0.5  # the share of the words that must be shared
WORD = re.compile(r"[^\W_]+", re.UNICODE)


def stem(word: str) -> str:
    """A rough root, so 'races' and 'race', 'parties' and 'party' meet. Plain text, no model."""
    for tail in ("ing", "ed", "er", "es", "s"):
        if word.endswith(tail) and len(word) - len(tail) >= 3:
            word = word[: -len(tail)]
            break
    if word.endswith("y"):
        return word[:-1] + "i"
    return word[:-1] if word.endswith("e") and len(word) > 3 else word


def word_set(text: str) -> frozenset[str]:
    return frozenset(
        stem(w) for w in (m.lower() for m in WORD.findall(text)) if w not in STOP and len(w) > 1
    )


def share(have: frozenset[str], wanted: frozenset[str], over: int) -> float:
    return len(have & wanted) / over if over else 0.0
