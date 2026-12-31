"""A space in numbers-free mode (ADR 0009, decision 7). Pure functions, no I/O.

With the user's numbers-free setting on, a space shows no weight, measurement, calorie or macro
figure: not on the page, not in what the API sends, not in what Prime reads or says. It shows
words and shapes instead (the direction of a trend, how many check-ins, a target set or reached,
a bar), so the page is still useful and does not look broken. Which measures hold such figures is
``domain/space_body.hidden_ids``.

Workout figures (reps, lifted weights, run times) are not hidden, as Health's Gym does not hide
them in this mode: only the body and what is eaten are.

Hiding is done over what is already drawn, so the page, the API and Prime's tools all start from
the same finished blocks and cannot disagree: ``hide_blocks`` for the blocks, ``censor`` for the
items (their figures dropped, never replaced by a made-up one) and ``redact`` for a figure typed
into free text.
"""

import re
from collections.abc import Collection, Sequence
from dataclasses import replace
from decimal import Decimal
from typing import Any
from uuid import UUID

from nexus.domain.errors import InvalidInput
from nexus.domain.space_block_shapes import Figure, RenderedBlock
from nexus.domain.spaces import Item, MeasureData, NoteData, PersonData, ResultData, TaskData

HIDDEN_TEXT = "Hidden (numbers-free)"
CHECK_IN = "Check-in"
_NONE: Figure = {"text": "", "value": 0.0}

# 78 kg, 1,850 kcal, 62.5kg, 165 cm, 12 st: a figure with a body or food unit, in free text.
_FIGURE = re.compile(
    r"\d[\d,.]*\s?(?:kgs?|kilos?|lbs?|pounds?|stones?|st|kcals?|cals?|calories|cm|g|grams?)\b",
    re.IGNORECASE,
)
_REDACTED = "(figure hidden)"


def redact(text: str) -> str:
    """``text`` with any figure given in a body or food unit taken out."""
    return _FIGURE.sub(_REDACTED, text)


def unredact(given: Any, was: Any) -> Any:
    """What to save for free text that came back from a page drawn without its figures, so the
    words that stand in for one never replace it: unchanged text keeps ``was``, the original;
    changed text that still holds them is refused."""
    if not isinstance(given, str) or _REDACTED not in given:
        return given
    if isinstance(was, str) and given == redact(was):
        return was
    raise InvalidInput(
        "This text has a figure that is hidden in numbers-free mode, and saving it now would "
        "lose the figure. Turn numbers back on to edit it, or write it without the hidden part."
    )


def _words(direction: str | None) -> str | None:
    return {"up": "up", "down": "down", "flat": "no change"}.get(direction or "")


def _trend(d: dict[str, Any]) -> dict[str, Any]:
    return {
        **d,
        "points": [],
        "target": None,
        "unit": "",
        "change": _words(d.get("direction")),
        "hidden": True,
    }


def _fill(d: dict[str, Any]) -> dict[str, Any]:
    return {**d, "done": _NONE, "total": _NONE, "remaining": _NONE, "shape": "bar", "hidden": True}


def _row(row: dict[str, Any], hidden: Collection[str]) -> dict[str, Any]:
    if row["itemId"] in hidden:
        if row["kind"] == "result":
            return {**row, "title": CHECK_IN, "figure": None}
        return {**row, "detail": None}  # a measure: its target is a figure
    if row["kind"] in ("note", "task", "person"):
        return {
            **row,
            "title": redact(row["title"]),
            "detail": redact(row["detail"]) if row.get("detail") else row.get("detail"),
        }
    return row


def hide_blocks(
    blocks: Sequence[RenderedBlock], hidden: Collection[UUID], *, redacting: bool
) -> list[RenderedBlock]:
    """The blocks with the figures of the ``hidden`` items taken out: a trend over such a measure
    says its direction and how many check-ins and not the numbers, a fill is a bar with no counts,
    a list drops figures and targets. With ``redacting``, free text loses any figure typed into
    it in a body or food unit."""
    ids = {str(i) for i in hidden}
    out: list[RenderedBlock] = []
    for block in blocks:
        data: Any = dict(block["data"])
        match block["block"]:
            case "trend" if data["itemId"] in ids:
                data = _trend(data)
            case "fill" if data["itemId"] in ids:
                data = _fill(data)
            case "list":
                data = {**data, "rows": [_row(r, ids) for r in data["rows"]]}
            case "notes" if redacting:
                data = {**data, "notes": [{**n, "text": redact(n["text"])} for n in data["notes"]]}
            case "table" if redacting:
                data = {
                    **data,
                    "rows": [
                        {**r, "note": redact(r["note"]) if r.get("note") else r.get("note")}
                        for r in data["rows"]
                    ],
                }
            case "flags" if redacting:
                data = {
                    **data,
                    "flags": [{**f, "label": redact(f["label"])} for f in data["flags"]],
                    "undated": [{**u, "label": redact(u["label"])} for u in data["undated"]],
                }
        out.append({**block, "data": data})
    return out


def censor(items: Sequence[Item], hidden: Collection[UUID], *, redacting: bool) -> tuple[Item, ...]:
    """The items without the figures that are hidden: a measure loses its target, a result its
    value (it reads 0 and ``hidden`` says it is not real), and with ``redacting`` free text loses
    figures typed into it."""
    out: list[Item] = []
    for item in items:
        data = item.data
        match data:
            case MeasureData() if item.id in hidden:
                data = data.model_copy(update={"target": None})
            case ResultData() if item.id in hidden:
                data = data.model_copy(update={"value": Decimal(0)})
            case NoteData() if redacting:
                data = data.model_copy(update={"text": redact(data.text) or data.text})
            case TaskData() if redacting:
                data = data.model_copy(update={"title": redact(data.title)})
            case PersonData() if redacting and data.note:
                data = data.model_copy(update={"note": redact(data.note)})
        out.append(replace(item, data=data))
    return tuple(out)
