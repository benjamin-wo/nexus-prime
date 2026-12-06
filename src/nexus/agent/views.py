"""The view catalog (ADR 0002): the hand-built views the web can show beside a turn.

A view is a screen the web app already knows how to draw (the month outlook, the budgets,
the ledger, a trip's money), opened with params. Each has a spec here: its name, a
description written for the model, a Pydantic model for its params, a stable key, a
summary built by code from what the tool found, and whether it is planned, live or held.
Only live views are ever sent to a client; a planned one is catalogued so it can be
described and tested before its screen exists.

Today a view opens only when a domain tool the agent called comes back with an answer
(ADR 0001's mapping, kept by ADR 0002 as the safety net). This module is the one place that
says which tool opens which view, and every other tool is listed as opening none. A test
fails for a tool that is in neither list, so a new tool cannot be added without deciding.

A tool reports what it *resolved* ("Japan" became a trip id, "this month" became 2026-11),
so the view shows what the answer was built from. Params are the query the web endpoint
takes, named as that endpoint names them, and never a user id: the signed-in user is the
tenant, and every params model refuses fields it doesn't name. The ``topic`` is worded here
from the same values, and the ``summary`` figures come from the use case's result, never
from the model.
"""

import copy
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from nexus.application.budgets import BudgetStatus
from nexus.application.ledger_questions import Figures
from nexus.application.month_outlook import MonthOutlook
from nexus.application.ports import Page
from nexus.application.trips import TripView
from nexus.domain.errors import InvalidInput
from nexus.domain.money import Money, minor_units

# The shape of a view's params and event. Bump a view's version only when a param is
# renamed or removed; adding one is not a change.
VERSION = 1

# What the web endpoint accepts for a search (``GET /api/transactions``, ``search``).
MAX_SEARCH = 100

# How many budgets a summary names: the most used first. The view shows the rest.
SUMMARY_BUDGETS = 5

EN_DASH = "\u2013"  # a range of days: 1-31 Oct
DASH = f" {EN_DASH} "  # between two dates: 28 Sep - 3 Oct

# Headline figures, JSON-ready: money as {"amount", "currency"} as the web API sends it.
type Summary = dict[str, Any]


class ViewKind(StrEnum):
    MONTH_OUTLOOK = "finance.month_outlook"
    BUDGETS = "finance.budgets"
    TRANSACTIONS = "finance.transactions"
    TRIP_BUDGET = "travel.trip_budget"
    SPENDING = "finance.spending"
    AFFORDABILITY = "finance.affordability"


class ViewStatus(StrEnum):
    PLANNED = "planned"  # catalogued, no screen yet: never sent to a client
    LIVE = "live"
    HELD = "held"  # built but kept back (a regulatory question, say): never sent either


# --- params -----------------------------------------------------------------------------


class ViewParams(BaseModel):
    """What a view is opened with. Unknown fields are refused, so a user id (or anything
    else a caller made up) can't ride along to the client."""

    model_config = ConfigDict(extra="forbid", frozen=True)


Month = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM")]


class MonthParams(ViewParams):
    month: Month


class TransactionsParams(ViewParams):
    """The filters ``GET /api/transactions`` takes, named as it names them. Only the ones
    that apply are set; a flag that is off is left out rather than sent as false."""

    direction: Literal["in", "out", "move"] | None = None
    start: date | None = None
    end: date | None = None
    category_id: UUID | None = None
    uncategorized: Literal[True] | None = None
    search: str | None = Field(None, min_length=1, max_length=MAX_SEARCH)
    source: str | None = None
    include_deleted: Literal[True] | None = None


class TripBudgetParams(ViewParams):
    trip_id: UUID


class SpendingParams(ViewParams):
    month: Month
    category_id: UUID | None = None


class AffordabilityParams(ViewParams):
    month: Month
    trip_id: UUID | None = None


# --- summaries --------------------------------------------------------------------------


def _money(value: Money | None) -> dict[str, str] | None:
    """Money as the web API sends it, to the currency's minor units: the figure as it is
    shown and said ("1400.00", not the four places it is stored to)."""
    if value is None:
        return None
    shown = value.amount.quantize(Decimal(1).scaleb(-minor_units(value.currency)))
    return {"amount": str(shown), "currency": value.currency}


def _outlook_summary(result: MonthOutlook) -> Summary:
    return {
        "status": result.status,
        "received": _money(result.received),
        "spent": _money(result.spent),
        "overall": _money(result.overall),
        "headroom": _money(result.headroom),
        "shortfall": _money(result.shortfall),
    }


def _budgets_summary(result: Sequence[BudgetStatus]) -> Summary:
    used = sorted(result, key=lambda s: s.percent, reverse=True)
    return {
        "count": len(result),
        "over": sum(1 for s in result if s.percent >= 100),
        "budgets": [
            {
                "name": s.name,
                "spent": _money(s.spent),
                "limit": _money(s.budget.limit),
                "percent": s.percent,
            }
            for s in used[:SUMMARY_BUDGETS]
        ],
    }


def _transactions_summary(result: Page | Figures) -> Summary:
    # A search lists rows in their own currencies, so only the count is a headline; a
    # ledger question adds them up in the home currency.
    if isinstance(result, Page):
        return {"count": result.total}
    return {"count": result.count, "total": _money(result.total), "truncated": result.truncated}


def _trip_summary(result: TripView) -> Summary:
    spending = result.spending
    return {
        "budget": _money(result.trip.budget),
        "spent": _money(spending.spent),
        "left": _money(spending.left),
        "percent": spending.percent,
        "to_spend": _money(result.to_spend),
    }


def _nothing(_: object) -> None:
    return None


# --- the catalog ------------------------------------------------------------------------


def _bare(view: ViewKind) -> Callable[[Any], str]:
    """The key of a view there is only ever one of: its name."""
    return lambda _: view.value


@dataclass(frozen=True, slots=True)
class ViewSpec:
    """One view in the catalog. ``description`` is for the model: what the view shows and
    when to use it. ``key`` gives the stable view id from the params (the same id again
    updates the view in place); ``summary`` gives the headline figures from the use case's
    result, or None when it has none worth saying."""

    name: ViewKind
    description: str
    params: type[ViewParams]
    key: Callable[[Any], str]
    summary: Callable[[Any], Summary | None]
    status: ViewStatus
    version: int = VERSION

    def validate(self, raw: Mapping[str, object]) -> ViewParams:
        """The params, checked; raises ``pydantic.ValidationError`` when they don't fit."""
        return self.params.model_validate(dict(raw))


CATALOG: dict[ViewKind, ViewSpec] = {
    spec.name: spec
    for spec in (
        ViewSpec(
            ViewKind.MONTH_OUTLOOK,
            "The month at a glance: money in and out so far, the bills and pay still to "
            "come, and what should be left at the end. Use it for how a month is going.",
            MonthParams,
            _bare(ViewKind.MONTH_OUTLOOK),
            _outlook_summary,
            ViewStatus.LIVE,
        ),
        ViewSpec(
            ViewKind.BUDGETS,
            "Each budget for a month with what is spent against it. Use it for how the "
            "user's budgets stand.",
            MonthParams,
            _bare(ViewKind.BUDGETS),
            _budgets_summary,
            ViewStatus.LIVE,
        ),
        ViewSpec(
            ViewKind.TRANSACTIONS,
            "The ledger filtered by dates, direction, category or text. Use it when the "
            "user wants to see the transactions behind an answer.",
            TransactionsParams,
            _bare(ViewKind.TRANSACTIONS),
            _transactions_summary,
            ViewStatus.LIVE,
        ),
        ViewSpec(
            ViewKind.TRIP_BUDGET,
            "One trip's money: its budget, what is spent and booked, and what is left. Use "
            "it for how a trip's spending is going.",
            TripBudgetParams,
            lambda p: f"{ViewKind.TRIP_BUDGET.value}:{p.trip_id}",
            _trip_summary,
            ViewStatus.LIVE,
        ),
        ViewSpec(
            ViewKind.SPENDING,
            "Where the money went in a month, by category, against the month before. Use "
            "it for questions about spending patterns.",
            SpendingParams,
            _bare(ViewKind.SPENDING),
            _nothing,
            ViewStatus.PLANNED,
        ),
        ViewSpec(
            ViewKind.AFFORDABILITY,
            "Whether a purchase or a trip fits a month: the month's outlook with the cost "
            "taken off. Use it for 'can I afford ...' questions.",
            AffordabilityParams,
            _bare(ViewKind.AFFORDABILITY),
            _nothing,
            ViewStatus.PLANNED,
        ),
    )
}


# The tools that open a view, and the view each opens.
SURFACING: dict[str, ViewKind] = {
    "month_outlook": ViewKind.MONTH_OUTLOOK,
    "list_budgets": ViewKind.BUDGETS,
    "find_transactions": ViewKind.TRANSACTIONS,
    "query_ledger": ViewKind.TRANSACTIONS,
    "trip_status": ViewKind.TRIP_BUDGET,
}

# Every other tool. Writes open nothing in v1; neither do lookups, the calculator, a
# currency check or the tools that read something no view shows yet.
NON_SURFACING = frozenset(
    {
        "add_bill", "add_category", "add_to_itinerary", "add_to_trip", "add_trip_cover",
        "add_trip_todo", "add_wallet", "answer_email", "calculate", "cash_flow",
        "change_itinerary_entry", "combine_duplicate_transactions", "connect_email",
        "create_trip", "delete_category", "delete_transaction", "delete_trip", "delete_wallet",
        "edit_transaction", "email_status", "explain_category", "find_duplicates", "find_ideas",
        "find_likely_moves", "find_places", "flight_prices", "flight_status", "forward_email",
        "keep_plan_fresh", "label_trip_day", "list_bills", "list_categories",
        "list_category_rules", "list_ious", "list_split_habits", "list_subscriptions",
        "list_trips", "list_wallets", "load_skill", "log_expense", "log_move",
        "log_receipt_expense", "mark_as_move", "mark_bill_paid", "merge_category",
        "place_info", "plan_record", "product_prices", "record_income", "record_trade",
        "remove_bill", "remove_budget", "remove_category_rule", "remove_from_itinerary",
        "remove_from_trip", "remove_pay_schedule", "remove_split_habit", "rename_category",
        "research_plan", "research_to_trip", "research_trip", "restore_transaction",
        "set_budget", "set_category_rule", "set_market_alerts", "set_pay_schedule",
        "set_split_habit", "set_timezone", "set_usual_card", "set_usual_salary", "set_voice",
        "settle_up", "show_dividends", "show_pay_schedule", "show_plan", "show_portfolio",
        "show_voice", "show_watchlist", "snooze_bill", "spending_summary", "split_bill",
        "split_trip_costs", "stock_levels", "test_email_setup", "they_paid", "trade_history",
        "transaction_updates", "undo_last_change", "unwatch_stock", "update_trip",
        "update_wallet", "watch_stock", "web_search", "what_moved_today",
    }
)  # fmt: skip


# The one tool that opens a view by its own choice rather than by the mapping above: Prime
# names the view and its params, and ``resolve`` checks them. It is neither surfacing (no
# single view is its default) nor non-surfacing (opening views is all it does), so it is a
# class of its own; ``opened_by`` lets it open any live view, and nothing else.
PRESENT = "present"

# At most this many views a turn through ``present``, and at most one of them the focus.
MAX_PRESENTED = 3


def is_classified(tool: str) -> bool:
    """Whether the catalog has decided about this tool (opens a view, or none)."""
    return tool in SURFACING or tool in NON_SURFACING or tool == PRESENT


@dataclass(frozen=True, slots=True)
class ViewRef:
    """One view a turn shows: which view, the params it is opened with, why it opened, and
    the headline figures (from code) when the tool's result had any."""

    view: ViewKind
    params: ViewParams
    topic: str  # for the caption: "Opened because you asked about <topic>"
    summary: Summary | None = None
    focus: bool = True  # a tool's view is the focus; ``present`` chooses
    spec: ViewSpec = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        spec = CATALOG[self.view]
        if not isinstance(self.params, spec.params):
            raise TypeError(f"{self.view} takes {spec.params.__name__}")
        object.__setattr__(self, "spec", spec)

    @property
    def view_id(self) -> str:
        """Stable across a turn and the next: the same id updates the view in place."""
        return self.spec.key(self.params)

    @property
    def query(self) -> dict[str, Any]:
        """The params as the client gets them: JSON values, only the ones that are set."""
        return self.params.model_dump(mode="json", exclude_none=True)

    def event(self, message_id: str, as_of: datetime) -> dict[str, Any]:
        """The ``view.show`` event body. ``as_of`` is when the tool read the data."""
        return {
            "view_id": self.view_id,
            "view": self.view.value,
            "version": self.spec.version,
            "params": self.query,
            "focus": self.focus,
            "topic": self.topic,
            "as_of": as_of.isoformat(),
            "summary": copy.deepcopy(self.summary),
            "message_id": message_id,
        }


def opened_by(tool: str, ref: ViewRef) -> bool:
    """Whether the catalog lets ``tool`` open this view. The graph checks it, so a tool
    can't open a view the catalog doesn't give it, nor one that isn't live. ``present``
    may open any live view: it checked the view and params itself (``resolve``)."""
    allowed = tool == PRESENT or SURFACING.get(tool) is ref.view
    return allowed and ref.spec.status is ViewStatus.LIVE


def _ref(view: ViewKind, params: ViewParams, topic: str, result: object | None) -> ViewRef:
    summary = None if result is None else CATALOG[view].summary(result)
    return ViewRef(view, params, topic, summary)


def month_label(month: date) -> str:
    return f"{month:%B %Y}"


def _day(d: date, today: date, *, year: bool | None = None) -> str:
    show = d.year != today.year if year is None else year
    return f"{d.day} {d:%b}" + (f" {d.year}" if show else "")


def period_label(start: date | None, end: date | None, today: date) -> str | None:
    """A date range in few words: "1-31 Oct" (with an en dash), "28 Sep - 3 Oct", "from 1 Oct".
    The year only
    when it isn't this year (or the range crosses one). None when there are no dates."""
    if start is None:
        return f"to {_day(end, today)}" if end else None
    if end is None:
        return f"from {_day(start, today)}"
    if start == end:
        return _day(start, today)
    if start.year != end.year:
        return f"{_day(start, today, year=True)}{DASH}{_day(end, today, year=True)}"
    tail = f" {end.year}" if end.year != today.year else ""
    if start.month == end.month:
        return f"{start.day}{EN_DASH}{end.day} {end:%b}{tail}"
    return f"{start.day} {start:%b}{DASH}{end.day} {end:%b}{tail}"


def month_outlook_view(month: date, result: MonthOutlook | None = None) -> ViewRef:
    """The outlook for ``month``: any day of it, as the tool resolved it."""
    return _ref(
        ViewKind.MONTH_OUTLOOK,
        MonthParams(month=f"{month:%Y-%m}"),
        f"your outlook for {month_label(month)}",
        result,
    )


def budgets_view(month: date, result: Sequence[BudgetStatus] | None = None) -> ViewRef:
    return _ref(
        ViewKind.BUDGETS,
        MonthParams(month=f"{month:%Y-%m}"),
        f"your budgets for {month_label(month)}",
        result,
    )


def trip_budget_view(trip_id: UUID, destination: str, result: TripView | None = None) -> ViewRef:
    """A trip's money, by the trip's id (never the name the user typed)."""
    return _ref(
        ViewKind.TRIP_BUDGET,
        TripBudgetParams(trip_id=trip_id),
        f"the {destination} trip's money",
        result,
    )


_DIRECTION_WORDS = {"out": "Spending", "in": "Money in", "move": "Transfers"}


def transactions_view(
    *,
    today: date,
    start: date | None = None,
    end: date | None = None,
    direction: str | None = None,
    category_id: UUID | None = None,
    category_name: str | None = None,
    uncategorized: bool = False,
    search: str | None = None,
    source: str | None = None,
    include_deleted: bool = False,
    result: Page | Figures | None = None,
) -> ViewRef | None:
    """The ledger filtered as the tool filtered it. Params carry only the filters that
    apply, named as ``GET /api/transactions`` names them. None when the filters can't be
    said to that endpoint (a search longer than it takes), so no view rather than a wrong
    one."""
    search = (search or "").strip() or None
    if search is not None and len(search) > MAX_SEARCH:
        return None
    # Validated, not built field by field: a direction the endpoint doesn't know fails here.
    params = TransactionsParams.model_validate(
        {
            "direction": direction,
            "start": start,
            "end": end,
            "category_id": category_id,
            "uncategorized": True if uncategorized else None,
            "search": search,
            "source": source,
            "include_deleted": True if include_deleted else None,
        }
    )
    subject = [
        *([category_name] if category_name else []),
        *(["Uncategorised"] if uncategorized else []),
        *([f"“{search}”"] if search else []),
    ]
    if not subject or direction in ("in", "move"):
        subject.insert(0, _DIRECTION_WORDS.get(direction or "", "Transactions"))
    parts = [*subject, *filter(None, [period_label(start, end, today)])]
    return _ref(ViewKind.TRANSACTIONS, params, ", ".join(parts), result)


# --- present: Prime chooses a view -------------------------------------------------------------


class ViewRefused(InvalidInput):
    """A ``present`` call the catalog can't show: an unknown or unavailable view, or params
    that don't fit it. The message names what would, so the model can fix the call."""


def live_views() -> list[ViewSpec]:
    """The views ``present`` may open, in catalog order."""
    return [s for s in CATALOG.values() if s.status is ViewStatus.LIVE]


def describe_params(spec: ViewSpec) -> str:
    """The params a view takes, for the model, from its params model's JSON schema:
    "month (YYYY-MM, required)", "direction (in, out or move)"."""
    schema = spec.params.model_json_schema()
    required = set(schema.get("required", ()))
    parts = []
    for name, prop in schema.get("properties", {}).items():
        notes = [n for n in (_hint(prop),) if n] + (["required"] if name in required else [])
        parts.append(f"{name} ({', '.join(notes)})" if notes else name)
    return ", ".join(parts)


_FORMATS = {"date": "YYYY-MM-DD", "uuid": "an id from an earlier tool result"}


def _hint(prop: Mapping[str, Any]) -> str:
    """A few words on what one param takes."""
    if prop.get("description"):
        return str(prop["description"])
    # An optional param is "anyOf: [<its type>, null]": describe its type.
    options = [o for o in prop.get("anyOf", [prop]) if o.get("type") != "null"]
    if not options:
        return ""
    option = options[0]
    if "enum" in option:
        values = [str(v) for v in option["enum"]]
        return values[0] if len(values) == 1 else f"{', '.join(values[:-1])} or {values[-1]}"
    if "const" in option:
        return "true or left out"
    if option.get("format") in _FORMATS:
        return _FORMATS[option["format"]]
    return ""


def _month_start(month: str) -> date:
    return date.fromisoformat(f"{month}-01")


def _topic(view: ViewKind, params: ViewParams, today: date) -> str:
    """Why the view opened, worded from its params, as the tools' builders word it."""
    match params:
        case MonthParams(month=month) if view is ViewKind.MONTH_OUTLOOK:
            return month_outlook_view(_month_start(month)).topic
        case MonthParams(month=month) if view is ViewKind.BUDGETS:
            return budgets_view(_month_start(month)).topic
        case TransactionsParams():
            ref = transactions_view(
                today=today,
                start=params.start,
                end=params.end,
                direction=params.direction,
                uncategorized=bool(params.uncategorized),
                search=params.search,
                source=params.source,
                include_deleted=bool(params.include_deleted),
            )
            return ref.topic if ref is not None else "your transactions"
        case TripBudgetParams():
            # Only the id is known here; the trip's name would need a read.
            return "the trip's money"
    return CATALOG[view].description.split(":")[0].lower()


def resolve(view: str, params: Mapping[str, object], *, today: date, focus: bool = True) -> ViewRef:
    """The view a ``present`` call names, checked against the catalog. Raises
    ``ViewRefused`` naming the allowed views or fields when it doesn't fit: an unknown
    view, one that is planned or held, or params the view's model refuses (a field it
    doesn't name, a user id among them, is refused too)."""
    allowed = ", ".join(s.name.value for s in live_views())
    try:
        kind = ViewKind(view)
    except ValueError:
        raise ViewRefused(f"there is no view called {view!r}. Views: {allowed}.") from None
    spec = CATALOG[kind]
    if spec.status is not ViewStatus.LIVE:
        raise ViewRefused(f"{kind.value} isn't available yet. Views: {allowed}.")
    try:
        checked = spec.validate(params)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in e['loc']) or 'params'}: {e['msg']}" for e in exc.errors()
        )
        raise ViewRefused(
            f"bad params for {kind.value} ({problems}). It takes: {describe_params(spec)}."
        ) from None
    return replace(ViewRef(kind, checked, _topic(kind, checked, today)), focus=focus)
