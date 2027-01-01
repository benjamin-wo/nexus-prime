"""From the composer's draft to the domain's space and items, and a one-line summary of a draft
(ADR 0009, plan step 3.6 groundwork). Pure functions, no I/O, nothing saved.

``draft_to_space`` turns a ``SpaceDraft`` into a ``Space`` and its ``Item`` s (``domain/spaces``):
real ids for the draft's short ones, carried through the layout; a course in metres; times in
seconds; a person's status as the domain names it; the user's currency on amounts, costs and the
budget; a stated result with no date taken on the user's today. The domain's own rules then run
(``new_item``, ``validate_layout``), and anything it refuses comes back as one ``DraftRefused``
that says which item and which rule, in sentences, without repeating what the user wrote.

``summarize_draft`` is the plain line a confirm card shows. It holds only what the draft holds:
the title, goal date, budget, the measures' titles and the blocks' headings.
"""

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any
from uuid import UUID, uuid4

from nexus.agent.space_composer import MAX_ITEMS, DraftItem, Shape, SpaceDraft
from nexus.agent.space_cut import Cut
from nexus.domain.blocks import ItemKind, Layout, LayoutError, validate_layout
from nexus.domain.errors import Conflict, InvalidInput
from nexus.domain.ledger import UserId
from nexus.domain.money import Money
from nexus.domain.spaces import (
    MAX_UNIT_LABEL,
    Item,
    ItemData,
    ItemId,
    PersonStatus,
    Space,
    SpaceId,
    block_items,
    new_item,
    new_space,
    parse_item,
    stated_currency,
)

_FOUR = Decimal("0.0001")
MAX_TRACKED_SHOWN = 4
_STATUS = {
    **dict.fromkeys(("yes", "in", "coming", "going", "confirmed", "attending"), PersonStatus.IN),
    **dict.fromkeys(("no", "out", "declined", "cannot come", "not coming"), PersonStatus.OUT),
    **dict.fromkeys(("maybe", "unsure", "tentative", "perhaps"), PersonStatus.MAYBE),
}  # anything else, and "invited", is waiting: the safe reading of a status nobody confirmed


class DraftRefused(InvalidInput):
    """The domain refused part of a draft. The message names the item (by its draft id) and the
    rule, and never repeats what the user wrote."""


@dataclass(frozen=True, slots=True)
class Converted:
    space: Space
    items: tuple[Item, ...]  # in the space's order, measures before their results
    ids: Mapping[str, ItemId]  # the draft's id for each item, and the real one


def adds_up_of(item: DraftItem) -> bool | None:
    """Whether a count or amount measure's results add up: what the draft says, else the usual
    reading (a count adds up; an amount, such as a balance, stands alone). ``None`` for any other
    item, which has no such thing."""
    if item.kind is not ItemKind.MEASURE or item.shape not in (Shape.COUNT_UP, Shape.AMOUNT):
        return None
    if item.shape is Shape.AMOUNT and not is_money(item):
        return None  # a plain number: no running total
    if item.adds_up is not None:
        return item.adds_up
    return item.shape is Shape.COUNT_UP


def _figure(value: Decimal | None) -> Decimal | None:
    """A stated figure to the four places the domain keeps (the request's own were no finer)."""
    return None if value is None else value.quantize(_FOUR, rounding=ROUND_HALF_EVEN).normalize()


_MONEY_UNITS = frozenset(
    "sgd usd eur gbp jpy myr aud nzd cad chf cny hkd twd krw thb idr php vnd inr $ s$ us$ € £ ¥ "
    "dollar dollars euro euros pound pounds yen cash money bucks".split()
)


def is_money(item: DraftItem) -> bool:
    """Whether an ``amount`` measure is money. The model sometimes calls anything with a figure an
    amount ("120g a day", "30 minutes"): one that names a unit that is not a currency is a plain
    number in that unit, never money. With no unit given, or a currency's, it is money."""
    unit = " ".join((item.unit or "").casefold().split())
    return not unit or unit in _MONEY_UNITS or item.currency is not None


def _money_code(item: DraftItem) -> str | None:
    """The currency a money measure was written in: its stated one, else a code given as its unit
    ("EUR", "S$"); None for the user's own."""
    for said in (item.currency, item.unit):
        try:
            if code := stated_currency(said):
                return code
        except InvalidInput:
            continue  # a word such as "dollars": money, but no code
    return None


def _unit_label(unit: str | None) -> str | None:
    """A short unit such as "kg"; one the domain cannot hold is left off, the title says it."""
    text = " ".join((unit or "").split())
    return text if 0 < len(text) <= MAX_UNIT_LABEL else None


def _measure(item: DraftItem, currency: str) -> dict[str, Any]:
    shape = item.shape or Shape.OTHER
    data: dict[str, Any] = {"kind": "measure", "label": item.title, "target": _figure(item.target)}
    match shape:
        case Shape.TIME_OVER_DISTANCE:
            if item.distance_km is None:
                raise InvalidInput("a time over a distance needs the distance")
            metres = (item.distance_km * 1000).quantize(Decimal(1), rounding=ROUND_HALF_EVEN)
            data |= {"unit": "distance_time", "distance_m": int(metres)}
        case Shape.COUNT_UP:
            data |= {"unit": "count", "adds_up": adds_up_of(item)}
        case Shape.AMOUNT if is_money(item):
            data |= {
                "unit": "amount",
                "currency": _money_code(item) or currency,
                "adds_up": adds_up_of(item),
            }
        case Shape.OTHER | Shape.AMOUNT:  # an amount in a unit that is not money is a number
            data |= {"unit": "number", "unit_label": _unit_label(item.unit)}
    return {k: v for k, v in data.items() if v is not None}


def _status(text: str | None) -> PersonStatus:
    return _STATUS.get(" ".join((text or "").lower().split()), PersonStatus.WAITING)


def _data(item: DraftItem, ids: Mapping[str, ItemId], currency: str, today: date) -> ItemData:
    """The domain data for one draft item, or ``InvalidInput`` from the domain's own checks."""
    raw: dict[str, Any]
    match item.kind:
        case ItemKind.MEASURE:
            raw = _measure(item, currency)
        case ItemKind.RESULT:
            if item.measure is None or item.measure not in ids:
                raise InvalidInput("a result belongs to a measure of the draft; none was named")
            raw = {
                "kind": "result",
                "measure_id": ids[item.measure],
                "value": _figure(item.value),
                "on": item.on or today,  # a stated result with no date happened today
            }
        case ItemKind.TASK:
            raw = {"kind": "task", "title": item.title, "due": item.due, "done": item.done}
        case ItemKind.PERSON:
            raw = {"kind": "person", "name": item.title, "status": _status(item.status)}
        case ItemKind.COST:
            raw = {
                "kind": "cost",
                "label": item.title,
                "amount": _figure(item.amount),
                "currency": stated_currency(item.currency) or currency,
            }
        case ItemKind.NOTE:
            raw = {"kind": "note", "text": item.title}
    return parse_item(raw)


def _own_currency(draft: SpaceDraft, home: str) -> str:
    """The currency the space's money is in: the budget's (the user's, unless one was written),
    else the first cost's that was written, else the user's. A cost written in another currency
    is left for the domain to refuse."""
    if draft.budget is not None:
        return stated_currency(draft.budget_currency) or home
    costs = (i for i in draft.items if i.kind is ItemKind.COST)
    return next((c for i in costs if (c := stated_currency(i.currency))), home)


def _refused(where: str, exc: Exception) -> DraftRefused:
    return DraftRefused(f"{where} was refused: {str(exc).removeprefix('That item was refused. ')}")


def _mapped(layout: Layout, ids: Mapping[str, ItemId]) -> dict[str, Any]:
    blocks = []
    for n, entry in enumerate(layout.blocks, start=1):
        missing = [i for i in entry.items if i not in ids]
        if missing:
            raise DraftRefused(
                f"Block {n} ('{entry.block}') names '{missing[0]}', which is not in the draft."
            )
        blocks.append(
            entry.model_copy(update={"items": tuple(str(ids[i]) for i in entry.items)}).model_dump(
                mode="json"
            )
        )
    return {"blocks": blocks}


def draft_to_space(
    draft: SpaceDraft,
    *,
    user_id: UserId,
    currency: str,
    today: date,
    now: datetime,
    new_id: Callable[[], UUID] = uuid4,
) -> Converted:
    """The ``Space`` and ``Item`` s a draft stands for, ready to be stored by a later step.

    ``currency`` is the user's (ISO code); it goes on the budget, planned costs and amount
    measures the request gave no other currency for. One it did give (a budget of €5,000, a cost
    of 300 USD) is kept as written, never relabelled and never converted: the space keeps its
    costs in one currency, so a cost in another than the budget's is refused. ``today`` dates a
    result the user gave no date for. Raises ``DraftRefused`` for anything the domain refuses: a
    person's name too long, a count that is not a whole number, a time past 100 hours, a layout
    that does not fit the items, and so on.
    """
    code = currency.strip().upper()
    try:
        code = _own_currency(draft, code)
    except InvalidInput as exc:
        raise _refused("The space", exc) from None
    ids: dict[str, ItemId] = {i.id: ItemId(new_id()) for i in draft.items}
    if len(ids) != len(draft.items):
        raise DraftRefused("The draft uses an item id twice.")
    try:
        budget = None if draft.budget is None else Money.of(_figure(draft.budget) or 0, code)
        space = new_space(
            user_id=user_id,
            title=draft.title,
            look=draft.look,
            now=now,
            goal_date=draft.goal_date,
            budget=budget,
            tracks_body=draft.tracks_body,
            id=SpaceId(new_id()),
        )
    except InvalidInput as exc:
        raise _refused("The space", exc) from None
    made: list[Item] = []
    # Measures and the rest first: a result needs its measure to exist.
    for item in sorted(draft.items, key=lambda i: i.kind is ItemKind.RESULT):
        where = f"Item '{item.id}' ({item.kind})"
        try:
            made.append(new_item(space, made, _data(item, ids, code, today), now, id=ids[item.id]))
        except (InvalidInput, Conflict) as exc:
            raise _refused(where, exc) from None
    try:
        layout = validate_layout(_mapped(draft.layout, ids), block_items(made))
    except LayoutError as exc:
        raise DraftRefused(str(exc)) from None
    return Converted(replace(space, layout=layout), tuple(made), ids)


# --- the summary line --------------------------------------------------------------------------


def _day(day: date, today: date) -> str:
    text = f"{day.day} {day:%b}"
    return text if day.year == today.year else f"{text} {day.year}"


def _amount(value: Decimal, currency: str | None) -> str:
    text = f"{value:,.0f}" if value == value.to_integral() else f"{value:,.2f}"
    return f"{currency} {text}" if currency else text


# A space made from fewer facts than this (an item, a date, a budget) opens nearly empty.
ENOUGH_FACTS = 3
MAX_NAMED = 8  # items of one kind the preview names
_NAMED = (
    (ItemKind.PERSON, "People"),
    (ItemKind.TASK, "To do"),
    (ItemKind.COST, "Costs"),
    (ItemKind.NOTE, "Notes"),
)


def is_bare(draft: SpaceDraft) -> bool:
    """Whether the draft holds too little to be worth opening: its user is asked for more first."""
    facts = len(draft.items) + (draft.goal_date is not None) + (draft.budget is not None)
    return facts < ENOUGH_FACTS


_KINDS = {
    ItemKind.PERSON: "people",
    ItemKind.TASK: "to do items",
    ItemKind.COST: "costs",
    ItemKind.NOTE: "notes",
    ItemKind.MEASURE: "measures",
    ItemKind.RESULT: "results",
}
_NAMEABLE = re.compile(r"^[^<>\n\r]{1,40}$")  # a title cut before it was checked, safe to show


def _left_out(cut: Sequence[Cut]) -> str:
    """What did not fit, by name when it is a few and clean, else by kind and count."""
    named = len(cut) <= MAX_NAMED and all(
        _NAMEABLE.match(title) and "://" not in title for _, title in cut
    )
    parts = []
    for kind, label in _KINDS.items():
        titles = [t for k, t in cut if k is kind]
        if titles:
            parts.append(f"{label} " + ", ".join(titles) if named else f"{label} ({len(titles)})")
    return f"Not included (a new space starts with at most {MAX_ITEMS} items): " + "; ".join(parts)


def name_contents(draft: SpaceDraft, cut: Sequence[Cut] = ()) -> str:
    """What the space would start with, a line for each kind of item and how many there are, so
    the user can see that what they said is in it, then what ``cut`` left out; "" when there is
    nothing to name. Titles are the draft's own."""
    lines = []
    for kind, heading in _NAMED:
        titles = [i.title for i in draft.items if i.kind is kind]
        if titles:
            more = f" and {len(titles) - MAX_NAMED} more" if len(titles) > MAX_NAMED else ""
            lines.append(f"{heading} ({len(titles)}): " + ", ".join(titles[:MAX_NAMED]) + more)
    if cut:
        lines.append(_left_out(cut))
    return "\n".join(lines)


def summarize_draft(draft: SpaceDraft, *, today: date, currency: str | None = None) -> str:
    """One plain line for a confirm card, such as ``Fitness test · 28 Jan · budget SGD 2,500 ·
    tracks 5k time, push-ups · shows: Race to the target, Push-ups to go``.

    Only what the draft holds: no total, no count, no figure worked out. A goal date in another
    year says the year; the measures are named, not their targets. A budget the request wrote in
    its own currency shows that one; ``currency`` is the user's, for one it did not.
    """
    parts = [draft.title]
    if draft.goal_date is not None:
        parts.append(_day(draft.goal_date, today))
    if draft.budget is not None:
        parts.append(
            "budget " + _amount(draft.budget, stated_currency(draft.budget_currency) or currency)
        )
    tracked = [i.title for i in draft.items if i.kind is ItemKind.MEASURE]
    if tracked:
        more = " and more" if len(tracked) > MAX_TRACKED_SHOWN else ""
        parts.append("tracks " + ", ".join(tracked[:MAX_TRACKED_SHOWN]) + more)
    parts.append("shows: " + ", ".join(b.heading for b in draft.layout.blocks))
    return " · ".join(parts)
