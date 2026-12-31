"""The shapes block data takes: what ``web/src/spaces/types.ts`` declares, as typed dicts.

Kept apart from ``space_blocks`` (which fills them in) so each stays a readable size. Every
figure is finished text plus a number, as the page never works out money or wording itself.
"""

from typing import Literal, TypedDict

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
    hidden: bool  # numbers-free: no figures, only the direction (``domain/space_hidden``)
    checkIns: int  # how many results; the only count a hidden trend gives
    targetSet: bool


class FillData(TypedDict):
    itemId: str
    measure: str
    done: Figure
    total: Figure
    remaining: Figure
    shape: Literal["marks", "bar"]
    fraction: float
    addsUp: bool
    hidden: bool  # numbers-free: a bar with no counts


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
    amount: Figure  # what it counts for: for a plan with payments, at least what was paid
    share: float
    spent: bool  # nothing is left to pay of it
    paid: Figure
    toPay: Figure
    paidShare: float  # paid / amount, 0 to 1: how much of the layer is filled
    words: str | None  # finished words for a plan with payments: "2,800.00 SGD paid, ..."


class Unavailable(TypedDict):
    itemId: str
    label: str
    reason: str  # finished words: "removed from your ledger", "in EUR, not SGD"


class LayersData(TypedDict):
    layers: list[Layer]
    total: Figure  # what the layers count for together: the committed total
    paid: Figure
    toPay: Figure
    budget: Figure | None
    left: Figure | None
    over: bool
    unavailable: list[Unavailable]


class PaymentLine(TypedDict):
    itemId: str
    label: str
    dateText: str | None
    amount: Figure


class PlanPay(TypedDict):
    """One planned cost and what was paid towards it, for its sheet."""

    planned: Figure
    counts: Figure
    paid: Figure
    toPay: Figure
    words: str | None
    payments: list[PaymentLine]
    unavailable: list[Unavailable]


class Flag(TypedDict):
    itemId: str
    label: str
    date: str
    dateText: str
    whenText: str
    state: Literal["done", "overdue", "today", "ahead"]
    at: float


class Undated(TypedDict):
    itemId: str
    label: str
    done: bool


class FlagsData(TypedDict):
    flags: list[Flag]
    todayAt: float | None
    undated: list[Undated]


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
