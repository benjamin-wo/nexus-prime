"""Measures whose figures can have a fraction: hours slept, a mock test score, a weight.

The saved ``count`` takes whole numbers only (books, push-ups), so a draft that calls such a
measure a count is read as a plain number instead, before anything is saved.
"""

import re
from decimal import Decimal

# What is measured, as a word of the title or unit, when it is never a count of whole things.
_WITH_FRACTIONS = frozenset(
    "hour hours hr hrs minute minutes min mins score scores kg km mile miles litre litres liter "
    "liters gram grams lb lbs percent temperature rating".split()
)


def has_fractions(title: str, unit: str | None, target: Decimal | None) -> bool:
    """Whether a measure drafted as a whole-number count is not one: its title or unit says hours,
    a score or a weight, or its target is not whole."""
    if target is not None and target != target.to_integral():
        return True
    words = re.findall(r"[a-z]+", f"{title} {unit or ''}".lower())
    return any(w in _WITH_FRACTIONS for w in words)
