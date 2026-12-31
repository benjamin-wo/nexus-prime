"""The block catalogue and the layout contract (ADR 0009, plan step 1.1). Pure rules, no I/O.

A space's page is a flat list of **blocks** chosen from a small library. Each block is filed
by the question it answers ("where is the money going?"), never by theme, so one block serves
a renovation as well as a party. This module is the one place that says which blocks exist,
what each takes, where its limits are and what replaces it when the data passes them. The web
client's ``web/src/spaces/types.ts`` repeats the names and limits, and one JSON fixture
(``tests/unit/fixtures/blocks_contract.json``) is checked by both sides so they cannot drift.

Prime picks and orders blocks and says which of the space's items each shows; it never writes
interface, sizes, colours, links or figures. A layout is a ``Layout``: ``parse_layout`` refuses
unknown fields and ``check_layout`` checks it against the space's own items. Both answer in
plain sentences a model can act on, as a bad ``present`` call does. A block never works out
money: it receives finished figures (see the web types).

References are living. A block over a collection (people, costs, tasks, notes, anything) names
no items by default and so shows every item of its kinds, now and later; naming ids narrows it.
A block over one measure (race, trend, fill) names exactly that measure and its results come
along on their own. ``resolve_items`` says which items a block shows, and ``live_blocks`` drops
references to items deleted since a layout was saved, so a saved layout still draws.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StringConstraints,
    ValidationError,
    field_validator,
)

# A layout has 1 to MAX_BLOCKS blocks, each with a heading of at most MAX_HEADING characters.
MAX_BLOCKS = 8
MAX_HEADING = 40
# The most items one block may name: the most items a space holds (a proposal, step 3.1).
MAX_BLOCK_ITEMS = 200
MAX_ID = 64


class ItemKind(StrEnum):
    """What a space owns (ADR 0009 decision 5). Step 3.1 gives each kind its own shape."""

    MEASURE = "measure"  # a number being tracked, with an optional target
    RESULT = "result"  # one recorded value of a measure
    TASK = "task"
    PERSON = "person"
    COST = "cost"
    NOTE = "note"


class BlockName(StrEnum):
    RACE = "race"
    TREND = "trend"
    FILL = "fill"
    TABLE = "table"
    LAYERS = "layers"
    FLAGS = "flags"
    LIST = "list"
    NOTES = "notes"


class BlockStatus(StrEnum):
    """Every block starts as ``trial``; ``live`` once the owner has approved its pictures;
    ``retired`` blocks stay drawable for saved spaces but are never offered again."""

    TRIAL = "trial"
    LIVE = "live"
    RETIRED = "retired"


class Look(StrEnum):
    """A named set of colours and optional drawings, picked by name only (decision 4)."""

    TRACK = "track"  # red, gold, cream
    PARTY = "party"  # plum, orange, mint


class Need(StrEnum):
    """A fact about the data a block cannot be drawn without. Unmet, the fallback is used."""

    TIMED_DISTANCE_TARGET = "timed_distance_target"  # a timed-distance measure with a target
    COUNTING_TARGET = "counting_target"  # a measure that counts up to a target
    DATED_TASK = "dated_task"  # a task that has a date


class Reference(StrEnum):
    """How a block's ``items`` are read."""

    COLLECTION = "collection"  # empty means every item of its kinds, now and later; ids narrow
    ONE_MEASURE = "one_measure"  # exactly one measure id; its results come along on their own


class Beyond(StrEnum):
    """What happens when the data passes a block's limit."""

    FALL_BACK = "fall_back"  # another block takes over
    RESHAPE = "reshape"  # the block draws a reduced form itself (a bar; the largest and Other)
    SEE_ALL = "see_all"  # no limit: the block shows the first few and a "See all" control


_NEED_TEXT: Mapping[Need, str] = MappingProxyType(
    {
        Need.TIMED_DISTANCE_TARGET: "a measure that is a time over a distance and has a target",
        Need.COUNTING_TARGET: "a measure that counts up to a target",
        Need.DATED_TASK: "a task with a date",
    }
)


class Limits(BaseModel):
    """Where a block stops working. ``needs`` must all hold for the block's own items; the
    counts apply to items of the kinds the block takes. What happens past a count is ``beyond``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_items: int | None = None
    max_units: int | None = None  # the largest count a measure may count up to
    beyond: Beyond
    needs: tuple[Need, ...] = ()


class BlockSpec(BaseModel):
    """One entry in the catalogue, written for the model that chooses blocks."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: BlockName
    version: int = Field(1, ge=1)
    question: str  # the question it answers, in the user's words
    description: str  # for the model: what it shows and what it needs, by question not theme
    kinds: tuple[ItemKind, ...]  # the item kinds it takes
    reference: Reference  # how the layout names its items
    limits: Limits
    when_not_to_use: str
    fallback: BlockName | None  # None only for the two blocks every chain ends at
    status: BlockStatus = BlockStatus.TRIAL


_ALL_KINDS = tuple(ItemKind)

_SPECS = (
    BlockSpec(
        name=BlockName.RACE,
        question="How far am I from my target?",
        description=(
            "Answers 'how far am I from my target?' for one timed measure. Draws a marker "
            "moving along a course toward a finish line that stands for the target, with each "
            "recorded result marked along the way and the gap still to close written out. "
            "Takes a measure that is a time over a fixed distance and has a target. Put that "
            "one measure's id in items; its results come along on their own, so never list "
            "results. Use it when there is one time to beat and the user wants to see the "
            "distance left."
        ),
        kinds=(ItemKind.MEASURE, ItemKind.RESULT),
        reference=Reference.ONE_MEASURE,
        limits=Limits(beyond=Beyond.FALL_BACK, needs=(Need.TIMED_DISTANCE_TARGET,)),
        when_not_to_use=(
            "The measure has no target, or is not a time over a distance: use trend. "
            "Do not use it to compare several measures."
        ),
        fallback=BlockName.TREND,
    ),
    BlockSpec(
        name=BlockName.TREND,
        question="Am I improving?",
        description=(
            "Answers 'am I improving?' for a measure that is recorded again and again. Plots "
            "the results over time as a line, draws the target as a reference line when there "
            "is one, and says which way the line has moved from the first result to the "
            "latest, without judging it. It is right from day one: before the first result it "
            "shows where the line will start. Takes one measure: put its id in items; its "
            "results come along on their own, so never list results. Use it for anything the "
            "user will measure repeatedly and wants to see change or hold steady."
        ),
        kinds=(ItemKind.MEASURE, ItemKind.RESULT),
        reference=Reference.ONE_MEASURE,
        limits=Limits(beyond=Beyond.FALL_BACK),
        when_not_to_use=(
            "The number only counts up to a total: use fill. Do not use it to compare "
            "different measures on one line, or for things that are ticked off, not measured."
        ),
        fallback=BlockName.LIST,
    ),
    BlockSpec(
        name=BlockName.FILL,
        question="How many more to go?",
        description=(
            "Answers 'how many more to go?' for a whole number that counts up to a target. "
            "Shows a row of marks that fill as the count grows, or a bar when the target is "
            "large, with how many are done and how many remain in words. Takes one measure that "
            "counts up and has a target: put its id in items."
        ),
        kinds=(ItemKind.MEASURE, ItemKind.RESULT),
        reference=Reference.ONE_MEASURE,
        limits=Limits(max_units=60, beyond=Beyond.RESHAPE, needs=(Need.COUNTING_TARGET,)),
        when_not_to_use=(
            "The measure has no target, goes down, or is a time over a distance: use trend or "
            "race. Do not use it for a target that is not a count."
        ),
        fallback=BlockName.LIST,
    ),
    BlockSpec(
        name=BlockName.TABLE,
        question="Who's in?",
        description=(
            "Answers 'who is in?' when each person in a group says yes, no or maybe, or has "
            "or hasn't done one thing. The only statuses are in, maybe, out and waiting; it "
            "lists each person with theirs and a tally above. Takes person items, up to 24; past "
            "that it falls back to list. Leave items empty to show every person, now and later; "
            "that is the normal choice. Name person ids only to show some of them."
        ),
        kinds=(ItemKind.PERSON,),
        reference=Reference.COLLECTION,
        limits=Limits(max_items=24, beyond=Beyond.FALL_BACK),
        when_not_to_use=(
            "The page is about what people said, sent or offered, where they are placed, or "
            "which stage each has reached: those are not yes or no, so use list or notes. Also "
            "not for more than 24 people, for organisations, or for anything that is not a "
            "person. A request that merely mentions people does not need it."
        ),
        fallback=BlockName.LIST,
    ),
    BlockSpec(
        name=BlockName.LAYERS,
        question="Where is the money going?",
        description=(
            "Answers 'where is the money going?' for a set of costs. Stacks the costs as "
            "layers sized by their share of the total, largest first, and shows how much of "
            "the space's budget is left or over when the space has one, and draws without one. "
            "Takes cost items. With more than 10 costs it shows the largest nine and groups "
            "the rest as Other. Every amount arrives already worked out. Leave items empty to "
            "show every cost, now and later; that is the normal choice. Name cost ids only to "
            "show some of them."
        ),
        kinds=(ItemKind.COST,),
        reference=Reference.COLLECTION,
        limits=Limits(max_items=10, beyond=Beyond.RESHAPE),
        when_not_to_use=(
            "The user wants each purchase on its own line: use list. "
            "Do not use it for amounts that are not costs."
        ),
        fallback=BlockName.LIST,
    ),
    BlockSpec(
        name=BlockName.FLAGS,
        question="What's next, and when?",
        description=(
            "Answers 'what is next, and when?' for tasks with dates. Pins the tasks along a "
            "line in date order and marks each as done, due today, overdue or still ahead. "
            "Takes task items that have dates, up to 12; past that it falls back to list. "
            "Leave items empty to show every task, now and later; that is the normal choice. "
            "Name task ids only to show some of them."
        ),
        kinds=(ItemKind.TASK,),
        reference=Reference.COLLECTION,
        limits=Limits(max_items=12, beyond=Beyond.FALL_BACK, needs=(Need.DATED_TASK,)),
        when_not_to_use=(
            "The tasks have no dates, come round again and again (daily, weekly, every few "
            "days), or there are more than 12: use list. Do not use it for things that are not "
            "tasks."
        ),
        fallback=BlockName.LIST,
    ),
    BlockSpec(
        name=BlockName.LIST,
        question="What is there, in full?",
        description=(
            "Answers 'what is there?' when nothing more specific fits. One plain row per "
            "item, with a figure and a done mark where the item has them; shows the first few "
            "and a 'See all' control for the rest. Takes any kind of item and any number. "
            "The safe choice when no other block fits, and where blocks fall back to. Leave "
            "items empty to show everything, now and later; set kinds to show only some "
            "kinds (for example just tasks). Name item ids only to show some items; kinds "
            "and ids are not used together."
        ),
        kinds=_ALL_KINDS,
        reference=Reference.COLLECTION,
        limits=Limits(beyond=Beyond.SEE_ALL),
        when_not_to_use=(
            "A more specific block fits the question: prefer it, because it shows the shape "
            "of the data and a list does not."
        ),
        fallback=None,
    ),
    BlockSpec(
        name=BlockName.NOTES,
        question="What did I write down?",
        description=(
            "Answers 'what did I write down?' for free text. Shows notes newest first as short "
            "paragraphs, the first few and a 'See all' control for the rest. Takes note items "
            "and any number of them. Leave items empty to show every note, now and later; "
            "that is the normal choice. Name note ids only to show some of them."
        ),
        kinds=(ItemKind.NOTE,),
        reference=Reference.COLLECTION,
        limits=Limits(beyond=Beyond.SEE_ALL),
        when_not_to_use=(
            "The items have dates, amounts, people or a count: use the block built for them. "
            "Do not use it for anything that is not a note."
        ),
        fallback=None,
    ),
)

CATALOGUE: Mapping[BlockName, BlockSpec] = MappingProxyType({s.name: s for s in _SPECS})

# Every chain of fallbacks ends at one of these.
TERMINAL: frozenset[BlockName] = frozenset({BlockName.LIST, BlockName.NOTES})


def spec(name: BlockName) -> BlockSpec:
    return CATALOGUE[name]


def fallback_chain(name: BlockName) -> tuple[BlockName, ...]:
    """The block, then each fallback in turn, ending at ``list`` or ``notes``.

    Raises ``ValueError`` for a loop or a chain that ends anywhere else, which the tests rule out.
    """
    chain = [name]
    while (nxt := CATALOGUE[chain[-1]].fallback) is not None:
        if nxt in chain:
            raise ValueError(f"fallback loop: {' -> '.join(chain)} -> {nxt}")
        chain.append(nxt)
    if chain[-1] not in TERMINAL:
        raise ValueError(f"fallback chain of {name} ends at {chain[-1]}, not list or notes")
    return tuple(chain)


# --- the space's items, as far as the checks need them ----------------------------------------


@dataclass(frozen=True, slots=True)
class SpaceItem:
    """What the block checks need to know about one of a space's items.

    Step 3.1 owns the real item shapes and builds these from them; only the facts the limits
    read are here. ``units`` is what a counting measure counts up to.
    """

    id: str
    kind: ItemKind
    target: bool = False  # a measure that has a target
    timed_distance: bool = False  # a measure that is a time over a distance
    counts_up: bool = False  # a measure that counts up toward its target
    units: int | None = None  # how many a counting measure counts to
    dated: bool = False  # a task that has a date
    measure: str | None = None  # a result's measure: the id of the measure it belongs to
    pays: str | None = None  # a payment's plan: the id of the planned cost it pays towards


def _has(items: Sequence[SpaceItem], kind: ItemKind, **facts: bool) -> bool:
    return any(i.kind is kind and all(getattr(i, k) == v for k, v in facts.items()) for i in items)


def _need_met(need: Need, items: Sequence[SpaceItem]) -> bool:
    match need:
        case Need.TIMED_DISTANCE_TARGET:
            return _has(items, ItemKind.MEASURE, timed_distance=True, target=True)
        case Need.COUNTING_TARGET:
            return _has(items, ItemKind.MEASURE, counts_up=True, target=True)
        case Need.DATED_TASK:
            return _has(items, ItemKind.TASK, dated=True)


def _own(name: BlockName, items: Sequence[SpaceItem]) -> list[SpaceItem]:
    kinds = CATALOGUE[name].kinds
    return [i for i in items if i.kind in kinds]


def _past_count(name: BlockName, items: Sequence[SpaceItem]) -> str | None:
    limits = CATALOGUE[name].limits
    mine = _own(name, items)
    if limits.max_items is not None and len(mine) > limits.max_items:
        return f"{name} takes at most {limits.max_items} items and this has {len(mine)}"
    if limits.max_units is not None:
        biggest = max((i.units or 0 for i in mine if i.counts_up), default=0)
        if biggest > limits.max_units:
            return f"{name} counts up to at most {limits.max_units} and this counts to {biggest}"
    return None


def limit_problem(name: BlockName, items: Sequence[SpaceItem]) -> str | None:
    """Why ``name`` cannot draw these items itself and another block must, or ``None``.

    ``items`` are the ones the block shows. A limit that makes the block draw a reduced form of
    its own (``Beyond.RESHAPE``) is not a problem here; see ``needs_reshape``.
    """
    block = CATALOGUE[name]
    limits = block.limits
    mine = _own(name, items)
    if not mine:
        # A collection over nothing yet (day one) is drawn as its empty state, not swapped.
        if block.reference is Reference.COLLECTION:
            return None
        return f"{name} needs a measure"
    for need in limits.needs:
        if not _need_met(need, mine):
            return f"{name} needs {_NEED_TEXT[need]}"
    if limits.beyond is Beyond.FALL_BACK:
        return _past_count(name, items)
    return None


def needs_reshape(name: BlockName, items: Sequence[SpaceItem]) -> bool:
    """True when the data is past a limit that the block itself handles (a bar for a large
    count; the largest nine costs and Other). The server does not swap the block."""
    if CATALOGUE[name].limits.beyond is not Beyond.RESHAPE:
        return False
    return limit_problem(name, items) is None and _past_count(name, items) is not None


def resolve_block(name: BlockName, items: Sequence[SpaceItem]) -> BlockName:
    """The block to draw: ``name`` when its limits hold for ``items``, otherwise the first
    block down its fallback chain whose limits hold. Always ends at ``list`` or ``notes``,
    which take any amount."""
    for candidate in fallback_chain(name):
        if limit_problem(candidate, items) is None:
            return candidate
    return fallback_chain(name)[-1]


# --- the layout --------------------------------------------------------------------------------

Heading = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_HEADING)
]
_TAG = re.compile(r"<[/!?]?[A-Za-z]")
ItemRef = Annotated[str, StringConstraints(min_length=1, max_length=MAX_ID)]


class LayoutBlock(BaseModel):
    """One block in a layout: which block, which version, which of the space's items it
    shows (by id) and a short heading. Nothing else is accepted: no sizes, colours, HTML,
    links or figures."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    block: Annotated[str, StringConstraints(min_length=1, max_length=MAX_ID)] = Field(
        description="a block name from the catalogue"
    )
    version: StrictInt = Field(description="the block's version, from the catalogue")
    items: tuple[ItemRef, ...] = Field(
        (),
        max_length=MAX_BLOCK_ITEMS,
        description=(
            "race, trend and fill: exactly one measure id. Other blocks: empty for every item "
            "of the kinds the block takes, now and later (the normal choice), or ids of this "
            "space's own items to show only those"
        ),
    )
    kinds: tuple[ItemKind, ...] = Field(
        (), description="list only, with items empty: show only items of these kinds"
    )
    heading: Heading = Field(description=f"a short title, at most {MAX_HEADING} characters")

    @field_validator("heading")
    @classmethod
    def _plain_text(cls, value: str) -> str:
        # Headings are drawn as text, so a lone "<" or ">" is fine; a tag, a link or a line break
        # is not.
        if _TAG.search(value) or any(c in value for c in "\n\r\t"):
            raise ValueError("heading must be plain text on one line: no HTML tags or line breaks")
        if "://" in value or "www." in value.lower():
            raise ValueError("heading must be plain text on one line: no links")
        return value


class Layout(BaseModel):
    """A space's page: a flat list of blocks, in the order they are drawn."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    blocks: tuple[LayoutBlock, ...] = Field(min_length=1, max_length=MAX_BLOCKS)


class LayoutError(ValueError):
    """A layout that cannot be used. ``problems`` are plain sentences saying what to change;
    the message lists them so it can go straight back to the model."""

    def __init__(self, problems: Sequence[str]) -> None:
        self.problems = tuple(problems)
        super().__init__(
            "The layout was refused. Fix these and send the whole layout again:\n"
            + "\n".join(f"- {p}" for p in self.problems)
        )


def _names() -> str:
    return ", ".join(CATALOGUE)


def _block_label(loc: tuple[Any, ...]) -> str:
    """'Block 2' for a location inside ``blocks[1]``, 'The layout' above it."""
    if len(loc) >= 2 and loc[0] == "blocks" and isinstance(loc[1], int):
        return f"Block {loc[1] + 1}"
    return "The layout"


def _problem(err: Mapping[str, Any]) -> str:
    loc = tuple(err["loc"])
    who = _block_label(loc)
    kind = err["type"]
    field = loc[-1] if loc else ""
    given = err.get("input")
    if kind == "extra_forbidden":
        allowed = "block, version, items, kinds, heading" if who != "The layout" else "blocks"
        return (
            f"{who} has an unknown field '{field}'. "
            f"{'A block' if who != 'The layout' else 'A layout'} has only: {allowed}. Remove it."
        )
    if kind == "missing":
        return f"{who} is missing '{field}'."
    if loc == ("blocks",) and kind in ("too_short", "too_long"):
        count = len(given) if isinstance(given, Sequence) else 0
        return f"A layout needs 1 to {MAX_BLOCKS} blocks; this has {count}."
    if field == "heading" and kind == "string_too_long":
        return (
            f"{who} heading is {len(str(given).strip())} characters; "
            f"the most is {MAX_HEADING}. Shorten it."
        )
    if field == "heading" and kind == "string_too_short":
        return f"{who} needs a heading of 1 to {MAX_HEADING} characters."
    if kind == "enum" and "kinds" in loc:
        allowed = ", ".join(ItemKind)
        return f"{who} kinds has '{given}', which is not an item kind. Use: {allowed}."
    if field == "items" and kind == "too_long":
        return f"{who} lists {len(given or ())} items; the most is {MAX_BLOCK_ITEMS}."
    if kind == "model_type" and not loc:
        return 'The layout must be an object like {"blocks": [...]}.'
    if kind == "model_type":
        return f"{who} must be an object with: block, version, items, heading (and kinds for list)."
    msg = str(err["msg"]).removeprefix("Value error, ")
    where = f"{who} {'.'.join(str(p) for p in loc[2:])}".strip() if who != "The layout" else who
    return f"{where}: {msg}."


def parse_layout(raw: object) -> Layout:
    """A layout from what the model sent (a dict), or ``LayoutError`` saying what is wrong:
    unknown fields, a missing field, a heading too long, too many or too few blocks."""
    if isinstance(raw, Layout):
        return raw
    try:
        return Layout.model_validate(raw)
    except ValidationError as exc:
        # A block that fails its own checks is dropped from the count, which would also read
        # as "no blocks"; the real fault is the one already reported.
        errors = [
            e
            for e in exc.errors(include_url=False)
            if not (e["loc"] == ("blocks",) and e["type"] == "too_short" and e["input"])
        ]
        problems = [_problem(e) for e in errors]
        raise LayoutError(list(dict.fromkeys(problems))) from None


def _kind_hint(kind: ItemKind) -> str:
    takers = [n for n, s in CATALOGUE.items() if kind in s.kinds]
    return f"Blocks that take {kind} items: {', '.join(takers)}."


def _effective_kinds(entry: LayoutBlock, block: BlockSpec) -> tuple[ItemKind, ...]:
    """The kinds a collection block shows when it names no ids: its own, narrowed by ``kinds``."""
    return tuple(k for k in block.kinds if not entry.kinds or k in entry.kinds)


def resolve_items(entry: LayoutBlock, items: Sequence[SpaceItem]) -> list[SpaceItem]:
    """The items ``entry`` shows right now, from the space's current ``items``.

    A collection block with no ids shows every item of its kinds, in the space's order; with ids
    it shows those that still exist, in the order named; layers also shows the payments of the
    plans it names, whether or not the layout names them. A measure block shows its measure and
    that measure's results, oldest first as the space lists them, or nothing when the measure is
    gone. Never raises: a missing id is simply not there.
    """
    block = CATALOGUE[BlockName(entry.block)]
    by_id = {i.id: i for i in items}
    if block.reference is Reference.ONE_MEASURE:
        measure = by_id.get(entry.items[0]) if entry.items else None
        if measure is None or measure.kind is not ItemKind.MEASURE:
            return []
        results = [i for i in items if i.kind is ItemKind.RESULT and i.measure == measure.id]
        return [measure, *results]
    if entry.items:
        named = [by_id[i] for i in entry.items if i in by_id]
        if block.name is not BlockName.LAYERS:
            return named
        paying = {i.id for i in named}
        return [*named, *(i for i in items if i.pays in paying and i.id not in entry.items)]
    kinds = _effective_kinds(entry, block)
    return [i for i in items if i.kind in kinds]


def live_blocks(layout: Layout, items: Sequence[SpaceItem]) -> tuple[LayoutBlock, ...]:
    """The blocks of a saved ``layout`` that can still be drawn, after items were deleted.

    A block names ids that no longer exist: they are dropped from it. A measure block whose
    measure is gone is dropped whole. So is a collection block whose every named id is gone,
    because with no ids left it would otherwise start showing everything. A block with no ids
    to begin with is untouched. The result can be empty.
    """
    by_id = {i.id: i for i in items}
    kept: list[LayoutBlock] = []
    for entry in layout.blocks:
        known = BlockName(entry.block) if entry.block in BlockName else None
        if known is not None and CATALOGUE[known].reference is Reference.ONE_MEASURE:
            measure = by_id.get(entry.items[0]) if entry.items else None
            if measure is not None and measure.kind is ItemKind.MEASURE:
                kept.append(entry)
        elif not entry.items:
            kept.append(entry)
        elif named := tuple(i for i in entry.items if i in by_id):
            kept.append(
                entry if named == entry.items else entry.model_copy(update={"items": named})
            )
    return tuple(kept)


def _check_references(
    label: str, entry: LayoutBlock, block: BlockSpec, by_id: Mapping[str, SpaceItem]
) -> list[str]:
    name = block.name
    problems: list[str] = []
    if len(set(entry.items)) != len(entry.items):
        twice = sorted({i for i in entry.items if entry.items.count(i) > 1})
        problems.append(f"{label} names {', '.join(twice)} more than once. Name each item once.")
    if entry.kinds and name is not BlockName.LIST:
        problems.append(f"{label} has kinds, which only list takes. Remove kinds from this block.")
    elif entry.kinds and entry.items:
        problems.append(
            f"{label} has both items and kinds. Leave items empty to show some kinds, "
            "or name items and drop kinds."
        )
    if len(set(entry.kinds)) != len(entry.kinds):
        problems.append(f"{label} names a kind more than once. Name each kind once.")
    if block.reference is Reference.ONE_MEASURE:
        if len(set(entry.items)) != 1:
            problems.append(
                f"{label} shows one measure: items must hold exactly one measure id "
                f"(this has {len(set(entry.items))}). Its results come along on their own."
            )
    elif not entry.items:
        return problems
    for ref in dict.fromkeys(entry.items):
        item = by_id.get(ref)
        if item is None:
            problems.append(
                f"{label} refers to '{ref}', which is not one of this space's items. "
                "Use only item ids from the space's item list."
            )
        elif block.reference is Reference.ONE_MEASURE:
            if item.kind is not ItemKind.MEASURE:
                problems.append(
                    f"{label} needs the id of a measure, but '{ref}' is a {item.kind} item. "
                    "Results come along with their measure; never list them."
                )
        elif item.kind not in block.kinds:
            takes = ", ".join(block.kinds)
            problems.append(
                f"{label} cannot show '{ref}', a {item.kind} item; {name} takes: {takes}. "
                f"{_kind_hint(item.kind)}"
            )
    return problems


def check_layout(
    layout: Layout, items: Sequence[SpaceItem], *, allow_retired: bool = False
) -> list[str]:
    """Every problem with ``layout`` for a space that owns ``items``, as sentences that say what
    to change. Empty means valid. New layouts refuse a retired block; a saved one may keep it
    (``allow_retired``).

    A layout is valid when every block and version is known, a measure block names exactly one
    measure, every id named is one of this space's own items of a kind the block takes, and no
    block repeats over the same data. "The same data" is what the blocks resolve to now: two
    blocks over an empty collection repeat only when they would show the same kinds. A collection
    block with no ids is always valid, even over a space with none of those items yet. The count
    of blocks and the heading length are checked by ``parse_layout``.
    """
    by_id = {i.id: i for i in items}
    problems: list[str] = []
    seen: dict[tuple[str, bool, frozenset[str]], int] = {}
    for n, entry in enumerate(layout.blocks, start=1):
        label = f"Block {n} ('{entry.block}')"
        try:
            name = BlockName(entry.block)
        except ValueError:
            problems.append(f"{label} is not in the catalogue. Use one of: {_names()}.")
            continue
        block = CATALOGUE[name]
        if entry.version != block.version:
            problems.append(
                f"{label} has no version {entry.version}. The version is {block.version}."
            )
        if block.status is BlockStatus.RETIRED and not allow_retired:
            problems.append(f"{label} is retired and cannot be used in a new layout.")
        mine = _check_references(label, entry, block, by_id)
        problems.extend(mine)
        if mine:
            continue
        ids = frozenset(i.id for i in resolve_items(entry, items))
        key = (
            (entry.block, False, ids)
            if ids
            else (entry.block, True, frozenset(_effective_kinds(entry, block)))
        )
        if key in seen:
            problems.append(
                f"{label} repeats block {seen[key]} with the same items. "
                "Remove it or give it different items."
            )
        else:
            seen[key] = n
    return problems


def validate_layout(
    raw: object, items: Sequence[SpaceItem], *, allow_retired: bool = False
) -> Layout:
    """Parse and check in one step: the ``Layout``, or ``LayoutError`` with every problem."""
    layout = parse_layout(raw)
    problems = check_layout(layout, items, allow_retired=allow_retired)
    if problems:
        raise LayoutError(problems)
    return layout


def contract() -> dict[str, Any]:
    """The catalogue and limits as JSON-ready data: what the shared fixture holds and the web
    types repeat."""
    return {
        "looks": [look.value for look in Look],
        "item_kinds": [k.value for k in ItemKind],
        "statuses": [s.value for s in BlockStatus],
        "layout_limits": {
            "max_blocks": MAX_BLOCKS,
            "max_heading": MAX_HEADING,
            "max_block_items": MAX_BLOCK_ITEMS,
        },
        "blocks": [s.model_dump(mode="json") for s in CATALOGUE.values()],
        "chains": {n.value: [c.value for c in fallback_chain(n)] for n in CATALOGUE},
    }
