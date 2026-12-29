"""What each block is handed (ADR 0009, plan step 3.1). Pure functions, no I/O.

A space plus its items becomes finished data for each block of its layout, in the shapes
``web/src/spaces/types.ts`` declares (the keys are the page's, so camelCase): every figure as
text with the raw number beside it, every share, gap and direction already worked out, and the
wording of days from the user's own today. The page never adds, converts or formats anything, so
everything it shows is decided and tested here. ``tests/unit/test_space_blocks.py`` reads
``types.ts`` and fails if the two disagree on a field.

Money is read from the ledger, never copied: a linked cost's amount comes in through
``RenderContext.ledger``, and a transaction missing from it (deleted, or its link cleared) is a
cost that was removed, which is left out of the figures and not a failure. Costs are summed in
one currency (the budget's, else the first cost's, else the user's home currency); one in another
currency cannot be added and is left out in the same way.

Reading a layout: ``render_space`` drops what a deleted item left behind (``live_blocks``), then
``render_block`` takes the block asked for, or, when the data passes its limit, the block that
``resolve_block`` falls back to, and says so in ``fellBackFrom``. A count's results are
additions and its total is their sum; any other measure stands at its latest result.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, tzinfo
from decimal import Decimal
from typing import Literal, TypedDict
from uuid import UUID

from nexus.domain.blocks import (
    BlockName,
    LayoutBlock,
    SpaceItem,
    live_blocks,
    needs_reshape,
    resolve_block,
    resolve_items,
    spec,
)
from nexus.domain.money import Money
from nexus.domain.spaces import (
    Better,
    CostData,
    Item,
    MeasureData,
    NoteData,
    PersonData,
    PersonStatus,
    ResultData,
    Space,
    TaskData,
    UnitKind,
    block_items,
)

LIST_VISIBLE = 8  # rows a list shows before "See all"
NOTES_VISIBLE = 5
MAX_LAYERS = 10  # past this many costs: the largest nine and "Other"
_TITLE_CUT = 80
_REMOVED = "Removed from your ledger"


# --- the shapes (what types.ts declares) ------------------------------------------------------


class Figure(TypedDict):
    text: str
    value: float


class RaceMark(TypedDict):
    itemId: str
    label: str
    time: Figure
    at: float


class RaceData(TypedDict):
    itemId: str
    measure: str
    distance: str
    distanceMetres: int
    target: Figure
    start: Figure | None
    best: Figure | None
    gap: str | None
    gapMetres: float | None
    gapDistance: str | None
    ahead: str | None
    progress: float
    marks: list[RaceMark]


class TrendPoint(TypedDict):
    itemId: str
    date: str
    dateText: str
    value: Figure


class TrendData(TypedDict):
    itemId: str
    measure: str
    unit: str
    points: list[TrendPoint]
    target: Figure | None
    direction: Literal["up", "down", "flat"] | None
    change: str | None
    lowerIsBetter: bool | None


class FillData(TypedDict):
    itemId: str
    measure: str
    done: Figure
    total: Figure
    remaining: Figure
    shape: Literal["marks", "bar"]
    fraction: float


class TableRow(TypedDict):
    itemId: str
    name: str
    status: str
    statusText: str
    note: str | None


class TableTally(TypedDict):
    status: str
    text: str
    count: int


class TableData(TypedDict):
    rows: list[TableRow]
    tally: list[TableTally]
    headline: Figure


class Layer(TypedDict):
    itemIds: list[str]
    label: str
    amount: Figure
    share: float
    spent: bool


class LayersData(TypedDict):
    layers: list[Layer]
    total: Figure
    budget: Figure | None
    left: Figure | None
    over: bool


class Flag(TypedDict):
    itemId: str
    label: str
    date: str
    dateText: str
    whenText: str
    state: Literal["done", "overdue", "today", "ahead"]
    at: float


class FlagsData(TypedDict):
    flags: list[Flag]
    todayAt: float | None


class ListRow(TypedDict):
    itemId: str
    kind: str
    title: str
    detail: str | None
    figure: Figure | None
    done: bool | None


class ListData(TypedDict):
    rows: list[ListRow]
    visible: int


class NoteRow(TypedDict):
    itemId: str
    text: str
    dateText: str | None


class NotesData(TypedDict):
    notes: list[NoteRow]
    visible: int


type BlockData = (
    RaceData | TrendData | FillData | TableData | LayersData | FlagsData | ListData | NotesData
)


class RenderedBlock(TypedDict):
    block: str
    version: int
    heading: str
    itemIds: list[str]
    fellBackFrom: str | None
    data: BlockData


@dataclass(frozen=True, slots=True)
class RenderContext:
    """What drawing needs from outside the space: the user's own today and zone, their home
    currency, and the amount of each ledger transaction a linked cost points at. A transaction
    that is deleted or missing is simply not in ``ledger``."""

    today: date
    zone: tzinfo
    home_currency: str
    ledger: Mapping[UUID, Money] = field(default_factory=dict)


# --- words and figures ------------------------------------------------------------------------


def format_number(value: Decimal) -> str:
    """12, 2.4, 1,250.5: no trailing zeros, thousands separated."""
    text = format(value.normalize(), ",f")
    return "0" if text in ("-0", "") else text


def format_seconds(seconds: Decimal) -> str:
    """A time as a clock: 0:45, 25:10, 1:23:45, and with tenths or hundredths when it has them
    (0:11.2)."""
    whole = int(seconds)
    fraction = seconds - whole
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    tail = f"{secs:02d}"
    if fraction:
        tail += format(fraction.normalize(), "f")[1:]  # ".5"
    return f"{hours}:{minutes:02d}:{tail}" if hours else f"{minutes}:{tail}"


def format_distance(metres: int) -> str:
    if metres < 1000:
        return f"{metres} m"
    return f"{format_number(Decimal(metres) / 1000)} km"


def day_text(day: date, today: date) -> str:
    """Tue 5 Jan, with the year when it is not this year's."""
    text = f"{day:%a} {day.day} {day:%b}"
    return text if day.year == today.year else f"{text} {day.year}"


def when_text(day: date, today: date) -> str:
    """Today, Tomorrow, Yesterday, in 3 days, 2 days ago."""
    delta = (day - today).days
    if delta == 0:
        return "Today"
    if delta == 1:
        return "Tomorrow"
    if delta == -1:
        return "Yesterday"
    return f"in {delta} days" if delta > 0 else f"{-delta} days ago"


def goal_text(space: Space, today: date) -> str | None:
    """How far off the goal date is, in the same words; None when the space has none."""
    return when_text(space.goal_date, today) if space.goal_date else None


def _fig(text: str, value: Decimal | float) -> Figure:
    return {"text": text, "value": float(value)}


def _money_fig(money: Money) -> Figure:
    return _fig(str(money), money.amount)


def _measure_text(m: MeasureData, value: Decimal) -> str:
    match m.unit:
        case UnitKind.DISTANCE_TIME:
            return format_seconds(value)
        case UnitKind.COUNT:
            return format_number(value)
        case UnitKind.AMOUNT:
            return str(Money(value, m.currency or ""))
        case UnitKind.NUMBER:
            text = format_number(value)
            return f"{text} {m.unit_label}" if m.unit_label else text


def _measure_fig(m: MeasureData, value: Decimal) -> Figure:
    return _fig(_measure_text(m, value), value)


def _share(part: Decimal, whole: Decimal) -> float:
    return round(float(part / whole), 6) if whole else 0.0


# --- reading the items ------------------------------------------------------------------------


def _measure_of(shown: Sequence[Item]) -> tuple[Item, MeasureData]:
    for item in shown:
        if isinstance(item.data, MeasureData):
            return item, item.data
    raise LookupError("no measure")  # callers draw a block only over its measure


def _results(shown: Sequence[Item], measure: Item) -> list[tuple[Item, ResultData]]:
    """The measure's results, oldest first; those on one day keep the order they were added."""
    found = [
        (i, i.data)
        for i in shown
        if isinstance(i.data, ResultData) and i.data.measure_id == measure.id
    ]
    return sorted(found, key=lambda pair: pair[1].on)


def _ledger_amount(item: Item, ctx: RenderContext) -> Money | None:
    data = item.data
    if not isinstance(data, CostData):
        return None
    if data.linked:
        return ctx.ledger.get(data.transaction_id) if data.transaction_id else None
    return Money.of(data.amount, data.currency) if data.amount and data.currency else None


# --- race -------------------------------------------------------------------------------------


def _metres_short(distance_m: int, target: Decimal, best: Decimal) -> Decimal:
    """How many metres short of the line the user would be when someone running at the target
    time crosses it: the course less what the user covers in the target time at their best
    pace. Negative when ahead, 0 when level. To a tenth of a metre."""
    return (Decimal(distance_m) * (1 - target / best)).quantize(Decimal("0.1"))


def _short_text(metres: Decimal) -> str:
    """The distance without its sign: 6.1 m, 588 m, 6.4 km."""
    size = abs(metres)
    if size >= Decimal("999.5"):
        return f"{format_number((size / 1000).quantize(Decimal('0.1')))} km"
    if size < 10:
        return f"{format_number(size.quantize(Decimal('0.1')))} m"
    return f"{format_number(size.quantize(Decimal(1)))} m"


def _race(shown: Sequence[Item], ctx: RenderContext) -> RaceData:
    item, m = _measure_of(shown)
    results = _results(shown, item)
    if m.target is None or m.distance_m is None:
        raise LookupError(
            "a race needs a timed measure with a target"
        )  # resolve_block ruled it out
    target = m.target
    start = results[0][1].value if results else None

    def position(value: Decimal) -> float:
        """How far along the course: 1 at or past the target, 0 at the start or behind it."""
        if start is None:
            return 0.0
        if value <= target:
            return 1.0
        span = start - target
        if span <= 0:
            return 0.0
        return round(max(0.0, min(1.0, float((start - value) / span))), 6)

    best = min((r.value for _, r in results), default=None)
    short = _metres_short(m.distance_m, target, best) if best is not None else None
    return {
        "itemId": str(item.id),
        "measure": m.label,
        "distance": format_distance(m.distance_m),
        "distanceMetres": m.distance_m,
        "target": _measure_fig(m, target),
        "start": _measure_fig(m, start) if start is not None else None,
        "best": _measure_fig(m, best) if best is not None else None,
        "gap": (
            f"{format_seconds(best - target)} to go" if best is not None and best > target else None
        ),
        "gapMetres": float(short) if short is not None else None,
        "gapDistance": _short_text(short) if short is not None else None,
        "ahead": (
            f"{format_seconds(target - best)} ahead" if best is not None and best < target else None
        ),
        "progress": position(best) if best is not None else 0.0,
        "marks": [
            {
                "itemId": str(i.id),
                "label": day_text(r.on, ctx.today),
                "time": _measure_fig(m, r.value),
                "at": position(r.value),
            }
            for i, r in results
        ],
    }


# --- trend ------------------------------------------------------------------------------------


def _unit_text(m: MeasureData) -> str:
    match m.unit:
        case UnitKind.DISTANCE_TIME:
            return "time"
        case UnitKind.COUNT:
            return "count"
        case UnitKind.AMOUNT:
            return m.currency or ""
        case UnitKind.NUMBER:
            return m.unit_label or ""


def _change_text(m: MeasureData, first: Decimal, last: Decimal) -> str:
    if last == first:
        return "no change"
    word = "up" if last > first else "down"
    gap = abs(last - first)
    if m.unit is UnitKind.DISTANCE_TIME:
        return f"{word} {format_seconds(gap)}"
    return f"{word} {_measure_text(m, gap)}"


def _trend(shown: Sequence[Item], ctx: RenderContext) -> TrendData:
    item, m = _measure_of(shown)
    results = _results(shown, item)
    running = Decimal(0)
    points: list[TrendPoint] = []
    values: list[Decimal] = []
    for i, r in results:
        value = r.value
        if m.unit is UnitKind.COUNT:  # a count's line is its running total
            running += r.value
            value = running
        values.append(value)
        points.append(
            {
                "itemId": str(i.id),
                "date": r.on.isoformat(),
                "dateText": day_text(r.on, ctx.today),
                "value": _measure_fig(m, value),
            }
        )
    direction: Literal["up", "down", "flat"] | None = None
    change: str | None = None
    if len(values) >= 2:
        first, last = values[0], values[-1]
        direction = "up" if last > first else "down" if last < first else "flat"
        change = _change_text(m, first, last)
    return {
        "itemId": str(item.id),
        "measure": m.label,
        "unit": _unit_text(m),
        "points": points,
        "target": _measure_fig(m, m.target) if m.target is not None else None,
        "direction": direction,
        "change": change,
        "lowerIsBetter": None if m.better is None else m.better is Better.LOWER,
    }


# --- fill -------------------------------------------------------------------------------------


def _fill(shown: Sequence[Item]) -> FillData:
    item, m = _measure_of(shown)
    if m.target is None:
        raise LookupError("a fill needs a measure with a target")  # resolve_block ruled it out
    done = sum((r.value for _, r in _results(shown, item)), Decimal(0))
    left = max(m.target - done, Decimal(0))
    shape: Literal["marks", "bar"] = (
        "bar" if needs_reshape(BlockName.FILL, block_items(shown)) else "marks"
    )
    return {
        "itemId": str(item.id),
        "measure": m.label,
        "done": _measure_fig(m, done),
        "total": _measure_fig(m, m.target),
        "remaining": _measure_fig(m, left),
        "shape": shape,
        "fraction": round(min(float(done / m.target), 1.0), 6),
    }


# --- table ------------------------------------------------------------------------------------

_STATUS_TEXT = {
    PersonStatus.IN: "In",
    PersonStatus.MAYBE: "Maybe",
    PersonStatus.OUT: "Out",
    PersonStatus.WAITING: "Waiting",
}
_TALLY_ORDER = (PersonStatus.IN, PersonStatus.MAYBE, PersonStatus.WAITING, PersonStatus.OUT)


def _table(shown: Sequence[Item]) -> TableData:
    people = [(i, i.data) for i in shown if isinstance(i.data, PersonData)]
    counts = {s: sum(1 for _, p in people if p.status is s) for s in _TALLY_ORDER}
    return {
        "rows": [
            {
                "itemId": str(i.id),
                "name": p.name,
                "status": p.status.value,
                "statusText": _STATUS_TEXT[p.status],
                "note": p.note,
            }
            for i, p in people
        ],
        "tally": [
            {"status": s.value, "text": f"{n} {s.value}", "count": n}
            for s, n in counts.items()
            if n
        ],
        "headline": _fig(f"{counts[PersonStatus.IN]} in", counts[PersonStatus.IN]),
    }


# --- layers -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Cost:
    ids: list[str]
    label: str
    amount: Money
    spent: bool


def _layers(space: Space, shown: Sequence[Item], ctx: RenderContext) -> LayersData:
    found: list[_Cost] = []
    for item in shown:
        if not isinstance(item.data, CostData):
            continue
        amount = _ledger_amount(item, ctx)
        if amount is not None:
            found.append(_Cost([str(item.id)], item.data.label, amount, item.data.linked))
    currency = (
        space.budget.currency
        if space.budget
        else found[0].amount.currency
        if found
        else ctx.home_currency
    )
    costs = [c for c in found if c.amount.currency == currency]  # what can be added
    costs.sort(key=lambda c: -c.amount.amount)  # stable: ties keep the order they were added in
    if len(costs) > MAX_LAYERS:
        rest = costs[MAX_LAYERS - 1 :]
        costs = [
            *costs[: MAX_LAYERS - 1],
            _Cost(
                [i for c in rest for i in c.ids],
                "Other",
                sum((c.amount for c in rest), Money.zero(currency)),
                all(c.spent for c in rest),
            ),
        ]
    total = sum((c.amount for c in costs), Money.zero(currency))
    budget = space.budget
    left: Figure | None = None
    if budget is not None:
        gap = budget - total
        if gap.amount < 0:
            left = _fig(f"{-gap} over", -gap.amount)
        else:
            left = _fig(f"{gap} left", gap.amount)
    return {
        "layers": [
            {
                "itemIds": c.ids,
                "label": c.label,
                "amount": _money_fig(c.amount),
                "share": _share(c.amount.amount, total.amount),
                "spent": c.spent,
            }
            for c in costs
        ],
        "total": _money_fig(total),
        "budget": _money_fig(budget) if budget is not None else None,
        "left": left,
        "over": budget is not None and total > budget,
    }


# --- flags ------------------------------------------------------------------------------------


def _flags(shown: Sequence[Item], ctx: RenderContext) -> FlagsData:
    dated: list[tuple[date, Item, TaskData]] = [
        (i.data.due, i, i.data)
        for i in shown
        if isinstance(i.data, TaskData) and i.data.due is not None
    ]
    dated.sort(key=lambda t: t[0])  # stable: one day keeps the order the tasks were added in
    if not dated:
        return {"flags": [], "todayAt": None}
    first, last = dated[0][0], dated[-1][0]
    span = (last - first).days

    def along(day: date) -> float:
        return round((day - first).days / span, 6) if span else 0.5

    flags: list[Flag] = []
    for due, item, task in dated:
        state: Literal["done", "overdue", "today", "ahead"] = (
            "done"
            if task.done
            else "overdue"
            if due < ctx.today
            else "today"
            if due == ctx.today
            else "ahead"
        )
        flags.append(
            {
                "itemId": str(item.id),
                "label": task.title,
                "date": due.isoformat(),
                "dateText": day_text(due, ctx.today),
                "whenText": when_text(due, ctx.today),
                "state": state,
                "at": along(due),
            }
        )
    on_line = first <= ctx.today <= last
    return {"flags": flags, "todayAt": along(ctx.today) if on_line else None}


# --- list and notes ---------------------------------------------------------------------------


def _cut(text: str) -> str:
    line = text.split("\n", 1)[0].strip()
    return line if len(line) <= _TITLE_CUT else line[: _TITLE_CUT - 1].rstrip() + "…"


def _measure_detail(m: MeasureData) -> str | None:
    parts: list[str] = []
    if m.distance_m is not None:
        parts.append(format_distance(m.distance_m))
    if m.target is not None:
        parts.append(f"target {_measure_text(m, m.target)}")
    text = ", ".join(parts)
    return text[:1].upper() + text[1:] if text else None


def _row(item: Item, by_id: Mapping[UUID, Item], ctx: RenderContext) -> ListRow:
    data = item.data
    row: ListRow = {
        "itemId": str(item.id),
        "kind": item.kind.value,
        "title": "",
        "detail": None,
        "figure": None,
        "done": None,
    }
    match data:
        case MeasureData():
            row["title"], row["detail"] = data.label, _measure_detail(data)
        case ResultData():
            owner = by_id.get(data.measure_id)
            if owner is not None and isinstance(owner.data, MeasureData):
                figure = _measure_fig(owner.data, data.value)
                row["title"], row["figure"] = figure["text"], figure
                row["detail"] = f"{owner.data.label}, {day_text(data.on, ctx.today)}"
            else:
                row["title"] = format_number(data.value)
                row["detail"] = day_text(data.on, ctx.today)
        case TaskData():
            row["title"], row["done"] = data.title, data.done
            row["detail"] = day_text(data.due, ctx.today) if data.due else None
        case PersonData():
            row["title"] = data.name
            status = _STATUS_TEXT[data.status]
            row["detail"] = f"{status}, {data.note}" if data.note else status
        case CostData():
            row["title"] = data.label
            amount = _ledger_amount(item, ctx)
            if amount is None:
                row["detail"] = _REMOVED
            else:
                row["detail"] = "Spent" if data.linked else "Planned"
                row["figure"] = _money_fig(amount)
        case NoteData():
            row["title"] = _cut(data.text)
    return row


def _list(shown: Sequence[Item], items: Sequence[Item], ctx: RenderContext) -> ListData:
    by_id: dict[UUID, Item] = {i.id: i for i in items}
    return {"rows": [_row(i, by_id, ctx) for i in shown], "visible": LIST_VISIBLE}


def _notes(shown: Sequence[Item], ctx: RenderContext) -> NotesData:
    notes = [(n, i.data, i) for n, i in enumerate(shown) if isinstance(i.data, NoteData)]
    notes.sort(key=lambda t: (t[2].created_at, t[0]), reverse=True)
    out: list[NoteRow] = []
    for _, data, item in notes:
        day = item.created_at.astimezone(ctx.zone).date()
        recent = -1 <= (day - ctx.today).days <= 0
        out.append(
            {
                "itemId": str(item.id),
                "text": data.text,
                "dateText": when_text(day, ctx.today) if recent else day_text(day, ctx.today),
            }
        )
    return {"notes": out, "visible": NOTES_VISIBLE}


# --- a block, a space -------------------------------------------------------------------------


def _data(
    name: BlockName, space: Space, shown: Sequence[Item], items: Sequence[Item], ctx: RenderContext
) -> BlockData:
    match name:
        case BlockName.RACE:
            return _race(shown, ctx)
        case BlockName.TREND:
            return _trend(shown, ctx)
        case BlockName.FILL:
            return _fill(shown)
        case BlockName.TABLE:
            return _table(shown)
        case BlockName.LAYERS:
            return _layers(space, shown, ctx)
        case BlockName.FLAGS:
            return _flags(shown, ctx)
        case BlockName.LIST:
            return _list(shown, items, ctx)
        case BlockName.NOTES:
            return _notes(shown, ctx)


def render_block(
    entry: LayoutBlock, space: Space, items: Sequence[Item], ctx: RenderContext
) -> RenderedBlock:
    """One block of a layout, finished. When the items it shows pass the block's limit, the
    block it falls back to is drawn instead over the same items and ``fellBackFrom`` names the
    one asked for."""
    asked = BlockName(entry.block)
    facts: list[SpaceItem] = block_items(items)
    by_id = {str(i.id): i for i in items}
    shown_facts = resolve_items(entry, facts)
    drawn = resolve_block(asked, shown_facts)
    shown = [by_id[f.id] for f in shown_facts]
    if drawn is not asked and spec(asked).reference.value == "one_measure" and not shown:
        drawn = BlockName.LIST  # its measure is gone: nothing to draw but an empty list
    return {
        "block": drawn.value,
        "version": spec(drawn).version,
        "heading": entry.heading,
        "itemIds": [str(i.id) for i in shown],
        "fellBackFrom": asked.value if drawn is not asked else None,
        "data": _data(drawn, space, shown, items, ctx),
    }


def render_space(space: Space, items: Sequence[Item], ctx: RenderContext) -> list[RenderedBlock]:
    """Every block of the space's layout, in order, over its items as they are now. Blocks whose
    items were deleted since the layout was saved are left out (``live_blocks``)."""
    known = {b.value for b in BlockName}
    kept = live_blocks(space.layout, block_items(items))
    return [render_block(e, space, items, ctx) for e in kept if e.block in known]
