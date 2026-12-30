"""A space and what it owns (ADR 0009 decision 5, plan step 3.1). Pure rules, no I/O.

A **space** is a page of the user's own for something they are working on. It owns its
**items**: measures and their results, tasks, people, costs and notes. Each kind has its own
checked shape, and a shape refuses fields it does not know. Records that live elsewhere stay
there: a cost either holds a planned amount or links to one of the user's ledger transactions,
whose amount is always read from the ledger and never copied here.

What the page draws is ``domain/space_blocks.py``; which blocks, in what order, is the space's
``Layout`` (``domain/blocks.py``), which ``with_layout`` checks against the space's own items.

A space that tracks the body (``tracks_body``) holds health data: its rows are exported and
deleted as such, and its use needs Health consent (checked where the space is changed, not here).
Nothing a user wrote may reach a log, so refusals never repeat the input and the text fields are
left out of ``repr``.
"""

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal, NewType
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    StrictBool,
    StrictInt,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    model_validator,
)

from nexus.domain.blocks import (
    MAX_BLOCKS,
    BlockName,
    ItemKind,
    Layout,
    LayoutBlock,
    Look,
    SpaceItem,
    check_layout,
    limit_problem,
    live_blocks,
    resolve_items,
    spec,
    validate_layout,
)
from nexus.domain.errors import Conflict, InvalidInput
from nexus.domain.ledger import UserId
from nexus.domain.money import Money

SpaceId = NewType("SpaceId", UUID)
ItemId = NewType("ItemId", UUID)

MAX_TITLE = 60
MAX_LABEL = 80  # a measure, task or cost
MAX_NAME = 60  # a person
MAX_PERSON_NOTE = 200
MAX_NOTE = 2000
MAX_UNIT_LABEL = 12
MAX_DISTANCE_M = 1_000_000  # 1,000 km
MAX_SECONDS = Decimal(360_000)  # 100 hours
MAX_ACTIVE_SPACES = 20
MAX_ITEMS = 200

_KEEP: Any = object()  # "leave this field as it is" in ``edit_space``
_CURRENCY = re.compile(r"^[A-Z]{3}$")


class SpaceStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class UnitKind(StrEnum):
    COUNT = "count"  # a whole number that counts up
    DISTANCE_TIME = "distance_time"  # seconds over a distance in metres
    AMOUNT = "amount"  # money
    NUMBER = "number"  # a free number, with an optional unit such as "kg"


class Better(StrEnum):
    LOWER = "lower"
    HIGHER = "higher"


class PersonStatus(StrEnum):
    IN = "in"
    MAYBE = "maybe"
    OUT = "out"
    WAITING = "waiting"


# --- text and numbers -------------------------------------------------------------------------


def _one_line(value: object) -> object:
    if not isinstance(value, str):
        return value
    kept = "".join(c for c in value if c.isspace() or unicodedata.category(c)[0] != "C")
    return " ".join(kept.split())


def _paragraphs(value: object) -> object:
    """Free text: line breaks kept, other control characters and trailing spaces dropped."""
    if not isinstance(value, str):
        return value
    kept = "".join(c for c in value if c in "\n \t" or not unicodedata.category(c).startswith("C"))
    return "\n".join(line.rstrip() for line in kept.replace("\r", "").split("\n")).strip()


Label = Annotated[
    str,
    BeforeValidator(_one_line),
    StringConstraints(min_length=1, max_length=MAX_LABEL),
    Field(repr=False),
]
Name = Annotated[
    str,
    BeforeValidator(_one_line),
    StringConstraints(min_length=1, max_length=MAX_NAME),
    Field(repr=False),
]
PersonNote = Annotated[
    str,
    BeforeValidator(_one_line),
    StringConstraints(min_length=1, max_length=MAX_PERSON_NOTE),
]
UnitLabel = Annotated[
    str,
    BeforeValidator(_one_line),
    StringConstraints(min_length=1, max_length=MAX_UNIT_LABEL),
]


def _no_float(value: object) -> object:
    if isinstance(value, float | bool):
        raise ValueError('write numbers and amounts as text, like "12.50", not as a float')
    return value


def _digits(value: Decimal) -> str:
    """50, never 5E+1, which is how a normalised Decimal writes itself."""
    return format(value, "f")


# At most NUMERIC(19,4); finite.
Number = Annotated[
    Decimal,
    BeforeValidator(_no_float),
    PlainSerializer(_digits, return_type=str, when_used="json"),
    Field(max_digits=19, decimal_places=4, allow_inf_nan=False, lt=10**12, gt=-(10**12)),
]
Currency = Annotated[str, StringConstraints(pattern=_CURRENCY.pattern)]


class _Data(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- the item shapes --------------------------------------------------------------------------


# A plain number in one of these units is a time: shown and typed as 15:20, never 920 seconds.
_SECONDS = frozenset({"s", "sec", "secs", "second", "seconds"})


class MeasureData(_Data):
    """A number being tracked: how it is counted, an optional target, and which way is better."""

    kind: Literal["measure"] = "measure"
    label: Label
    unit: UnitKind
    better: Better | None = (
        None  # lower for a time, higher for a count or amount; a number: as said
    )
    target: Number | None = None  # seconds, a count, an amount or a number, by ``unit``
    distance_m: StrictInt | None = None  # distance_time only: the course, in metres
    currency: Currency | None = None  # amount only
    # Count and amount only, and required there: do results add up (books read, money put
    # aside: a running total) or does each stand alone (push-ups in one go: the best counts)?
    adds_up: StrictBool | None = None
    unit_label: UnitLabel | None = None  # number only, such as "kg"

    @property
    def is_time(self) -> bool:
        """Whether its figures are seconds, to be read as a clock: a time over a distance, or a
        number counted in seconds (a run whose distance nobody gave, a plank)."""
        return self.unit is UnitKind.DISTANCE_TIME or (
            self.unit is UnitKind.NUMBER and (self.unit_label or "").casefold() in _SECONDS
        )

    @model_validator(mode="before")
    @classmethod
    def _default_direction(cls, raw: Any) -> Any:
        if isinstance(raw, Mapping) and raw.get("better") is None:
            unit = raw.get("unit")
            if unit == UnitKind.DISTANCE_TIME:
                return {**raw, "better": Better.LOWER}
            if unit in (UnitKind.COUNT, UnitKind.AMOUNT):
                return {**raw, "better": Better.HIGHER}
            # A free number has no usual direction (weight may go either way): left unstated.
        return raw

    @model_validator(mode="after")
    def _fits_its_unit(self) -> "MeasureData":
        u, extra = self.unit, []
        if u is UnitKind.DISTANCE_TIME:
            if self.distance_m is None or not 0 < self.distance_m <= MAX_DISTANCE_M:
                raise ValueError("distance_m is the course in metres, 1 to 1,000,000")
            if self.better is not Better.LOWER:
                raise ValueError("a time is better when lower")
            if self.target is not None and not 0 < self.target <= MAX_SECONDS:
                raise ValueError("target is a time in seconds, above 0")
        else:
            if self.distance_m is not None:
                extra.append("distance_m")
        if u is not UnitKind.AMOUNT and self.currency is not None:
            extra.append("currency")
        if u is not UnitKind.NUMBER and self.unit_label is not None:
            extra.append("unit_label")
        if u in (UnitKind.DISTANCE_TIME, UnitKind.NUMBER) and self.adds_up is not None:
            extra.append("adds_up")
        if extra:
            raise ValueError(f"{', '.join(extra)} does not go with the unit {u.value}")
        if u in (UnitKind.COUNT, UnitKind.AMOUNT) and self.adds_up is None:
            raise ValueError(
                "adds_up is required for a count or an amount: true when each result adds to a "
                "running total, false when each result stands alone (the best one counts)"
            )
        if u is UnitKind.COUNT:
            if self.better is not Better.HIGHER:
                raise ValueError("a count counts up, so higher is better")
            if self.target is not None and (
                self.target < 1 or self.target != self.target.to_integral()
            ):
                raise ValueError("target is a whole number above 0")
        if u is UnitKind.AMOUNT:
            if self.currency is None:
                raise ValueError("an amount needs a currency, such as SGD")
            if self.target is not None and self.target <= 0:
                raise ValueError("target is an amount above 0")
        return self


class ResultData(_Data):
    """One recorded value of a measure. Whether results add up is the measure's ``adds_up``;
    a measure that does not add up stands at its best result (a time, its lowest). It holds no
    free text."""

    kind: Literal["result"] = "result"
    measure_id: UUID
    value: Number
    on: date


class TaskData(_Data):
    kind: Literal["task"] = "task"
    title: Label
    due: date | None = None
    done: StrictBool = False


class PersonData(_Data):
    kind: Literal["person"] = "person"
    name: Name
    status: PersonStatus = PersonStatus.WAITING
    note: PersonNote | None = Field(None, repr=False)


class CostData(_Data):
    """A planned amount, or a link to one of the user's ledger transactions.

    A linked cost holds no amount: it is read from the ledger every time. When the transaction is
    deleted for good the link is cleared and ``linked`` stays true, so the page can say the cost
    was removed instead of breaking. A new link needs its ``transaction_id`` (``new_item``).

    A linked cost can be a payment towards a planned one (``pays``: the plan's id); the plan keeps
    its amount and ``settled`` says no more is to be paid (``domain/space_costs.py``).
    """

    kind: Literal["cost"] = "cost"
    label: Label
    amount: Number | None = Field(None, gt=0)  # planned
    currency: Currency | None = None  # planned
    linked: StrictBool = False
    transaction_id: UUID | None = None
    pays: UUID | None = None  # a payment: the planned cost it pays towards
    settled: StrictBool = False  # a planned cost: paid in full, whatever was planned

    @model_validator(mode="after")
    def _planned_or_linked(self) -> "CostData":
        if self.pays is not None and not self.linked:
            raise ValueError("pays goes with linked: true, a payment is a linked cost")
        if self.settled and self.linked:
            raise ValueError("settled is for a planned cost, not a linked one")
        if self.linked:
            if self.amount is not None or self.currency is not None:
                raise ValueError("a cost linked to a transaction has no amount of its own")
        else:
            if self.amount is None or self.currency is None:
                raise ValueError(
                    "a cost needs a planned amount and currency, or a linked transaction"
                )
            if self.transaction_id is not None:
                raise ValueError("transaction_id goes with linked: true")
        return self


class NoteData(_Data):
    kind: Literal["note"] = "note"
    text: Annotated[
        str,
        BeforeValidator(_paragraphs),
        StringConstraints(min_length=1, max_length=MAX_NOTE),
        Field(repr=False),
    ]


type ItemData = MeasureData | ResultData | TaskData | PersonData | CostData | NoteData
_ITEM: TypeAdapter[ItemData] = TypeAdapter(Annotated[ItemData, Field(discriminator="kind")])
_KINDS = tuple(k.value for k in ItemKind)


def _refusal(exc: ValidationError) -> InvalidInput:
    """What was wrong, by field name and rule only: never the value, which is the user's."""
    lines: list[str] = []
    for err in exc.errors(include_url=False, include_context=False, include_input=False):
        where = ".".join(str(p) for p in err["loc"] if not str(p).startswith("function-"))
        msg = str(err["msg"]).removeprefix("Value error, ")
        lines.append(f"{where}: {msg}" if where else msg)
    return InvalidInput("That item was refused. " + "; ".join(dict.fromkeys(lines)) + ".")


def parse_item(raw: object) -> ItemData:
    """An item's data from what was sent (an object with its ``kind``), or ``InvalidInput``
    saying which field broke which rule, without repeating what was written."""
    if not isinstance(raw, Mapping):
        raise InvalidInput("An item must be an object with a kind and its fields.")
    kind = raw.get("kind")
    if kind not in _KINDS:
        raise InvalidInput(f"kind must be one of: {', '.join(_KINDS)}.")
    try:
        return _ITEM.validate_python(dict(raw))
    except ValidationError as exc:
        raise _refusal(exc) from None


def item_to_json(data: ItemData) -> dict[str, Any]:
    """The item as JSON-ready data: money as text, dates as ISO, ids as text."""
    return data.model_dump(mode="json")


# --- the space and its items ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Item:
    id: ItemId
    space_id: SpaceId
    position: int  # the order the space lists its items in
    data: ItemData = field(repr=False)
    created_at: datetime
    updated_at: datetime

    @property
    def kind(self) -> ItemKind:
        return ItemKind(self.data.kind)


@dataclass(frozen=True, slots=True)
class Space:
    id: SpaceId
    user_id: UserId
    title: str = field(repr=False)
    look: Look
    goal_date: date | None
    budget: Money | None
    status: SpaceStatus
    tracks_body: bool  # holds health data: Health consent applies
    layout: Layout
    version: int  # optimistic concurrency: a change names the version it was made against
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


def clean_title(raw: str) -> str:
    title = _one_line(raw) if isinstance(raw, str) else ""
    if not isinstance(title, str) or not 1 <= len(title) <= MAX_TITLE:
        raise InvalidInput(f"A title is 1 to {MAX_TITLE} characters.")
    return title


def _check_budget(budget: Money | None) -> None:
    if budget is not None and not budget.is_positive:
        raise InvalidInput("A budget must be above zero.")


def plain_layout() -> Layout:
    """What a space shows when nothing better was chosen: everything but notes as a list, then
    the notes. Valid over any items, now and later."""
    kinds = tuple(k for k in ItemKind if k is not ItemKind.NOTE)
    return Layout(
        blocks=(
            LayoutBlock(block="list", version=1, items=(), kinds=kinds, heading="Everything"),
            LayoutBlock(block="notes", version=1, items=(), heading="Notes"),
        )
    )


def check_can_create(active_spaces: int) -> None:
    if active_spaces >= MAX_ACTIVE_SPACES:
        raise Conflict(f"You can have {MAX_ACTIVE_SPACES} active spaces. Archive one to make room.")


def new_space(
    *,
    user_id: UserId,
    title: str,
    look: Look,
    now: datetime,
    goal_date: date | None = None,
    budget: Money | None = None,
    tracks_body: bool = False,
    id: SpaceId | None = None,
) -> Space:
    """A new active space with the plain layout. The caller checks ``check_can_create``."""
    _check_budget(budget)
    return Space(
        id=id or SpaceId(uuid4()),
        user_id=user_id,
        title=clean_title(title),
        look=Look(look),
        goal_date=goal_date,
        budget=budget,
        status=SpaceStatus.ACTIVE,
        tracks_body=tracks_body,
        layout=plain_layout(),
        version=1,
        created_at=now,
        updated_at=now,
        archived_at=None,
    )


def _changed(space: Space, now: datetime, **changes: Any) -> Space:
    return replace(space, version=space.version + 1, updated_at=now, **changes)


def space_currency(space: Space, items: Sequence[Item]) -> str | None:
    """The one currency the space's costs are in: the budget's, else the first planned cost's;
    None when it has neither."""
    if space.budget is not None:
        return space.budget.currency
    for item in items:
        if isinstance(item.data, CostData) and item.data.currency is not None:
            return item.data.currency
    return None


_SIGNS = {"S$": "SGD", "US$": "USD", "€": "EUR", "£": "GBP"}  # only those that mean one thing


def stated_currency(text: str | None) -> str | None:
    """The currency someone stated ("EUR", "usd", "S$"), as its code; None when they gave none or
    only a bare "$", which is the user's own. Nothing is converted, and a sign that could mean
    two currencies is not guessed."""
    code = (text or "").strip().upper()
    code = _SIGNS.get(code, code)
    if code in ("", "$"):
        return None
    if len(code) != 3 or not code.isalpha() or not code.isascii():
        raise InvalidInput(f"{text!r} is not a currency code like EUR or USD.")
    return code


def edit_space(
    space: Space,
    items: Sequence[Item],
    now: datetime,
    *,
    title: str = _KEEP,
    look: Look = _KEEP,
    goal_date: date | None = _KEEP,
    budget: Money | None = _KEEP,
    tracks_body: bool = _KEEP,
) -> Space:
    """The space with the named fields changed; a field left out stays. Nothing changed, nothing
    bumped. A budget must be in the currency the space's planned costs are in."""
    changes: dict[str, Any] = {}
    if title is not _KEEP:
        changes["title"] = clean_title(title)
    if look is not _KEEP:
        changes["look"] = Look(look)
    if goal_date is not _KEEP:
        changes["goal_date"] = goal_date
    if budget is not _KEEP:
        _check_budget(budget)
        planned = {
            i.data.currency
            for i in items
            if isinstance(i.data, CostData) and i.data.currency is not None
        }
        if budget is not None and planned - {budget.currency}:
            raise InvalidInput(
                f"The costs are in {', '.join(sorted(planned))}; a budget must be in the same "
                "currency."
            )
        changes["budget"] = budget
    if tracks_body is not _KEEP:
        changes["tracks_body"] = bool(tracks_body)
    changes = {k: v for k, v in changes.items() if getattr(space, k) != v}
    return _changed(space, now, **changes) if changes else space


def archive(space: Space, now: datetime) -> Space:
    if space.status is SpaceStatus.ARCHIVED:
        return space
    return _changed(space, now, status=SpaceStatus.ARCHIVED, archived_at=now)


def unarchive(space: Space, now: datetime, *, active_spaces: int) -> Space:
    """Back to active; ``active_spaces`` is how many the user has now, this one not counted."""
    if space.status is SpaceStatus.ACTIVE:
        return space
    check_can_create(active_spaces)
    return _changed(space, now, status=SpaceStatus.ACTIVE, archived_at=None)


def with_layout(
    space: Space, raw: object, items: Sequence[Item], now: datetime, *, allow_retired: bool = False
) -> Space:
    """The space with a new layout, checked against its own items. ``LayoutError`` says what to
    change, in sentences the model can act on."""
    layout = validate_layout(raw, block_items(items), allow_retired=allow_retired)
    return _changed(space, now, layout=layout)


# --- items ------------------------------------------------------------------------------------


def block_items(items: Sequence[Item]) -> list[SpaceItem]:
    """The facts about each item that the block checks read (``domain/blocks.py``)."""
    out: list[SpaceItem] = []
    for item in items:
        d, ident = item.data, str(item.id)
        match d:
            case MeasureData():
                counts_up = d.unit is UnitKind.COUNT and d.better is Better.HIGHER
                out.append(
                    SpaceItem(
                        ident,
                        ItemKind.MEASURE,
                        target=d.target is not None,
                        timed_distance=d.unit is UnitKind.DISTANCE_TIME,
                        counts_up=counts_up,
                        units=int(d.target) if counts_up and d.target is not None else None,
                    )
                )
            case ResultData():
                out.append(SpaceItem(ident, ItemKind.RESULT, measure=str(d.measure_id)))
            case TaskData():
                out.append(SpaceItem(ident, ItemKind.TASK, dated=d.due is not None))
            case PersonData():
                out.append(SpaceItem(ident, ItemKind.PERSON))
            case CostData():
                pays = str(d.pays) if d.pays else None
                out.append(SpaceItem(ident, ItemKind.COST, pays=pays))
            case NoteData():
                out.append(SpaceItem(ident, ItemKind.NOTE))
    return out


def _block(name: BlockName, heading: str, fallback: str, **fields: Any) -> LayoutBlock:
    """A block of the catalogue's current version; a heading that is not plain text (a title
    the user wrote may hold a tag or a link) is swapped for ``fallback``."""
    try:
        return LayoutBlock(block=name, version=spec(name).version, heading=heading[:40], **fields)
    except ValidationError:
        return LayoutBlock(block=name, version=spec(name).version, heading=fallback, **fields)


def _block_for(owner: Item, facts: Sequence[SpaceItem]) -> LayoutBlock:
    """The block that shows an item of this kind, as the catalogue's own questions go: people
    are "who's in?", costs "where is the money going?", a measure the first of race, fill and
    trend whose limits it meets, tasks with a date "what's next?" and the rest a plain list."""
    data = owner.data
    this = str(owner.id)
    match data:
        case MeasureData():
            fact = [f for f in facts if f.id == this]
            name = next(
                (n for n in (BlockName.RACE, BlockName.FILL) if not limit_problem(n, fact)), None
            )
            return _block(name or BlockName.TREND, data.label, "Measure", items=(this,))
        case PersonData():
            return _block(BlockName.TABLE, "People", "People")
        case CostData():
            return _block(BlockName.LAYERS, "Costs", "Costs")
        case NoteData():
            return _block(BlockName.NOTES, "Notes", "Notes")
        case TaskData():
            if data.due is not None:
                return _block(BlockName.FLAGS, "Tasks", "Tasks")
            return _block(BlockName.LIST, "Tasks", "Tasks", kinds=(ItemKind.TASK,))
        case _:
            raise ValueError("a result is shown with its measure")


def layout_showing(layout: Layout, items: Sequence[Item], new: Item) -> Layout | None:
    """``layout`` as it must be for the page to show ``new`` (``items`` holds it): the same when
    a block already shows it, else with the default block for its kind added at the end (for a
    result, the block of its measure). ``None`` when the page has no room for another block or
    the block would not be a valid layout: the item is then saved but nothing shows it."""
    facts = block_items(items)
    if any(
        str(new.id) in {i.id for i in resolve_items(e, facts)} for e in live_blocks(layout, facts)
    ):
        return layout
    if len(layout.blocks) >= MAX_BLOCKS:
        return None
    owner = new
    if isinstance(new.data, ResultData):
        owner = _find(items, new.data.measure_id) or new
    grown = Layout(blocks=(*layout.blocks, _block_for(owner, facts)))
    return None if check_layout(grown, facts, allow_retired=True) else grown


def _find(items: Sequence[Item], item_id: UUID) -> Item | None:
    return next((i for i in items if i.id == item_id), None)


def _check_result(measure: MeasureData, result: ResultData) -> None:
    value = result.value
    if measure.unit is UnitKind.DISTANCE_TIME:
        if not 0 < value <= MAX_SECONDS:
            raise InvalidInput("A time is in seconds, above 0.")
    elif measure.unit is UnitKind.COUNT:
        if value < 0 or value != value.to_integral():
            raise InvalidInput("A count is a whole number, 0 or more.")
    elif measure.unit is UnitKind.AMOUNT and value < 0:
        raise InvalidInput("An amount is 0 or more.")


def _check_pays(items: Sequence[Item], data: CostData, old: Item | None, restoring: bool) -> None:
    """A payment pays towards a planned cost of this space (not itself, not another payment), and
    a planned cost that has payments stays one. A plan that is gone later leaves its payments as
    ordinary costs, so an item put back by Undo is not asked again."""
    held = old.data if old is not None and isinstance(old.data, CostData) else None
    if data.pays is not None and not restoring and (held is None or held.pays != data.pays):
        plan = _find([i for i in items if i is not old], data.pays)
        if plan is None or not isinstance(plan.data, CostData) or plan.data.linked:
            raise InvalidInput("A payment is towards a planned cost of this space; none matched.")
    if old is not None and data.linked and held is not None and not held.linked:
        if any(isinstance(i.data, CostData) and i.data.pays == old.id for i in items):
            raise InvalidInput("This cost has payments, so it stays planned: add the new one too.")


def _check_costs(
    space: Space,
    items: Sequence[Item],
    data: CostData,
    replacing: ItemId | None,
    restoring: bool,
) -> None:
    others = [i for i in items if i.id != replacing]
    if data.currency is not None:
        currency = space_currency(space, others)
        if currency is not None and currency != data.currency:
            raise InvalidInput(
                f"The costs in this space are in {currency}; this one is in {data.currency}. "
                f"Nothing is converted: ask for the amount in {currency}."
            )
    if data.transaction_id is not None and any(
        isinstance(i.data, CostData) and i.data.transaction_id == data.transaction_id
        for i in others
    ):
        raise Conflict("That transaction is already linked to a cost in this space.")
    _check_pays(items, data, _find(items, replacing) if replacing else None, restoring)


def _check_data(
    space: Space,
    items: Sequence[Item],
    data: ItemData,
    replacing: ItemId | None = None,
    *,
    restoring: bool = False,
) -> None:
    others = [i for i in items if i.id != replacing]
    if isinstance(data, ResultData):
        measure = _find(others, data.measure_id)
        if measure is None or not isinstance(measure.data, MeasureData):
            raise InvalidInput(
                "A result belongs to a measure of this space; that measure was not found."
            )
        _check_result(measure.data, data)
    elif isinstance(data, CostData):
        _check_costs(space, items, data, replacing, restoring)


def new_item(
    space: Space,
    items: Sequence[Item],
    data: ItemData,
    now: datetime,
    *,
    id: ItemId | None = None,
    restoring: bool = False,
) -> Item:
    """A new item at the end of the space's list, once the rules hold: at most 200 items, a
    result for a measure of this space and suited to it, costs in one currency, a transaction
    linked at most once. ``restoring``: Undo puts back an item that was valid when it went, so
    a payment whose plan has gone since is let through (it counts as an ordinary cost)."""
    if len(items) >= MAX_ITEMS:
        raise Conflict(f"A space holds {MAX_ITEMS} items. Remove some to add more.")
    if isinstance(data, CostData) and data.linked and data.transaction_id is None:
        raise InvalidInput("A linked cost needs the transaction to link.")
    _check_data(space, items, data, restoring=restoring)
    position = max((i.position for i in items), default=-1) + 1
    return Item(ItemId(id or uuid4()), space.id, position, data, now, now)


def _same_course(old: MeasureData, new: MeasureData) -> bool:
    """Whether a measure with results may be edited into ``new``: the same unit, course, currency
    and adds_up, or a count that stands alone and a plain number (hours, a score) in either
    direction, which keep every result."""
    if {old.unit, new.unit} == {UnitKind.COUNT, UnitKind.NUMBER}:
        count = old if old.unit is UnitKind.COUNT else new
        return count.adds_up is False and (old.distance_m, old.currency) == (
            new.distance_m,
            new.currency,
        )
    return (old.unit, old.distance_m, old.currency, old.adds_up) == (
        new.unit,
        new.distance_m,
        new.currency,
        new.adds_up,
    )


def edit_item(
    space: Space, items: Sequence[Item], item_id: UUID, data: ItemData, now: datetime
) -> Item:
    """The item with new data of the same kind. A measure that has results keeps the unit,
    course and currency its results were recorded in."""
    item = _find(items, item_id)
    if item is None:
        raise InvalidInput("That item is not in this space.")
    if data.kind != item.data.kind:
        raise InvalidInput("An item cannot change its kind; add a new one.")
    old = item.data
    if isinstance(old, MeasureData) and isinstance(data, MeasureData):
        mine = [
            i.data for i in items if isinstance(i.data, ResultData) and i.data.measure_id == item.id
        ]
        if old.unit is UnitKind.COUNT and data.unit is UnitKind.NUMBER and old.adds_up:
            raise InvalidInput(
                "A count whose results add up can't become a plain number: the running total "
                "would be lost. Keep it whole, or add a new measure for the fractions."
            )
        if mine and not _same_course(old, data):
            raise InvalidInput(
                "This measure has results recorded in its unit, so the unit, course, currency "
                "and whether results add up stay. Add a new measure instead (a count that "
                "stands alone may become a plain number)."
            )
        if old.unit is not data.unit:
            for result in mine:
                _check_result(data, result)  # a plain number may go back to a count if all whole
    if isinstance(data, CostData) and data.linked and data.transaction_id is None:
        raise InvalidInput("A linked cost needs the transaction to link.")
    _check_data(space, items, data, replacing=item.id)
    return replace(item, data=data, updated_at=now)


def ids_removed_with(items: Sequence[Item], item_id: UUID) -> set[ItemId]:
    """The ids that go when ``item_id`` is deleted: the item, and for a measure every result of
    it. Empty for an id the space does not hold."""
    item = _find(items, item_id)
    if item is None:
        return set()
    gone = {item.id}
    if isinstance(item.data, MeasureData):
        gone |= {
            i.id for i in items if isinstance(i.data, ResultData) and i.data.measure_id == item.id
        }
    return gone
