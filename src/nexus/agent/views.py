"""The view catalog (ADR 0005): the hand-built views Prime can bring into a conversation.

A view is a screen the app already draws (the month outlook, a trip's money, today's food),
opened with params. Each has a spec here: its name, a description written for the model, a
Pydantic model for its params, a stable key, the web path of its page, a caption, a summary
built by code from what the tool found, and the tools whose answers open it. This module is
the one place that says which view is which page (``view_links`` reads it) and which tool
opens which view; every other tool is listed as opening none. A test fails for a registered
tool that is in neither list, so a new tool cannot be added without deciding.

Figures in a summary come from the use case's result, never from the model, and params are
the query the page takes (never a user id: the signed-in user is the tenant). Health views
are wellness only: a summary says what the numbers are and which way a trend went, never
what they mean.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from nexus.agent.stage_views import build_stage_specs
from nexus.agent.view_capabilities import Capabilities, Surface, on_surface
from nexus.application.budgets import BudgetStatus
from nexus.application.energy import WeightOverview
from nexus.application.gym import Records, Today
from nexus.application.investments import Valuation
from nexus.application.month_outlook import MonthOutlook
from nexus.application.nutrition import DaySummary
from nexus.application.transactions import HomeSummary
from nexus.application.trips import TripView
from nexus.domain import itinerary
from nexus.domain.bookings import Booking, BookingKind
from nexus.domain.coach import WorkoutSuggestion
from nexus.domain.ledger import Split, Transaction
from nexus.domain.money import Money, minor_units
from nexus.domain.nutrition import SOURCE_AI
from nexus.domain.trips import Trip

# The shape of a view's params. Bump a view's version only when a param is renamed or
# removed; adding one is not a change.
VERSION = 1

# How many budgets, categories or records a summary names. The view shows the rest.
SUMMARY_ROWS = 5

# At most this many views a turn, and at most one of them the focus (ADR 0005).
MAX_PER_TURN = 3

# How many adjustments a month outlook takes (the same limit as the tool).
MAX_ADJUSTMENTS = 20

# What the prompt says about presenting a view: shown only when views are switched on.
PRESENT_RULE = (
    "- The web app can show a view of the user's data (a card) under your reply. Call present "
    "when the user asks about something a view shows (their month, budgets, spending, a "
    "trip's money, a trip's plans, portfolio, today's food and workout, weight trend, a "
    "workout or records): "
    "call the tool that answers first, then present. At most 3 views a turn, one of them "
    "the focus (focus true, the one that answers); any others get focus false. Present only "
    "the views that answer what was asked, never a neighbour of them: a trip's budget is "
    "travel.trip_budget, not also the trips list (travel.trips is only for 'show my trips'); "
    "a trip's plans or itinerary is travel.trip_plan and its money is travel.trip_budget, "
    "never both unless both were asked; "
    "what they ate today is health.today, not also the workout. Default to one view: add a "
    "second only when they asked about two different things (money and food in one message "
    "is two; a question about weight or food alone gets no money view, nor the reverse). "
    "Never present for a write (logging, setting a budget, deleting) or for small talk, "
    "thanks or a question about "
    "what you can do. The card carries its own figures: say only the figures a tool "
    "gave you, never ones from present.\n"
)

# Headline figures, JSON-ready: money as {"amount", "currency"} as the web API sends it.
type Summary = dict[str, Any]


class ViewKind(StrEnum):
    MONTH_OUTLOOK = "finance.month_outlook"
    ENTRY = "finance.entry"
    BUDGETS = "finance.budgets"
    SPENDING = "finance.spending"
    TRANSACTIONS = "finance.transactions"
    AFFORDABILITY = "finance.affordability"
    TRIP_BUDGET = "travel.trip_budget"
    TRIP_PLAN = "travel.trip_plan"
    TRIPS = "travel.trips"
    AREAS = "travel.areas"
    COMPARE_AREAS = "travel.compare_areas"
    AREA_NOTES = "travel.area_notes"
    ITINERARY = "travel.itinerary"
    PORTFOLIO = "invest.portfolio"
    TODAY = "health.today"
    WEIGHT_TREND = "health.weight_trend"
    WORKOUT = "health.workout"
    RECORDS = "health.records"


@dataclass(frozen=True, slots=True)
class ViewRef:
    """A view as a turn shows it: what it is (kind and params), whether it is the focus, and
    its caption and headline figures, both built by code from the use case's result."""

    kind: ViewKind
    view_id: str
    params: dict[str, Any]  # JSON-ready, unset fields left out
    focus: bool
    caption: str
    summary: dict[str, Any] | None

    def event(self) -> dict[str, Any]:
        """The ``view.show`` frame's data (and a reply's ``views`` entry)."""
        return {
            "view_id": self.view_id,
            "kind": self.kind.value,
            "params": self.params,
            "focus": self.focus,
            "caption": self.caption,
            "summary": self.summary,
        }

    def stored(self) -> dict[str, Any]:
        """What is kept with a reply: kind, params and focus, never figures."""
        return {"kind": self.kind.value, "params": self.params, "focus": self.focus}


class ViewStatus(StrEnum):
    PLANNED = "planned"  # catalogued, no card yet: never opened, so never scored as opened
    LIVE = "live"
    HELD = "held"  # built but kept back (a regulatory question, say)
    STAGE = "stage"  # Stage-only surface (ADR 0007): never offered to card tools


# --- params -----------------------------------------------------------------------------


class ViewParams(BaseModel):
    """What a view is opened with. Unknown fields are refused, so a user id (or anything
    else a caller made up) can't ride along to the client."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class NoParams(ViewParams):
    pass


Month = Annotated[str, Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM")]


class MonthParams(ViewParams):
    month: Month


class Adjustment(ViewParams):
    """An amount the user mentioned that isn't in their data yet, as ``month_outlook`` takes
    it: signed, in the home currency, as text ("-2000", "+2,308.42")."""

    amount: Annotated[str, Field(min_length=1, max_length=40)]
    label: Annotated[str, Field(max_length=80)] = ""


class OutlookParams(MonthParams):
    adjustments: tuple[Adjustment, ...] = Field((), max_length=MAX_ADJUSTMENTS)

    @field_validator("adjustments", mode="before")
    @classmethod
    def _from_text(cls, value: Any) -> Any:
        """Over the web the list arrives as a JSON string (a query parameter)."""
        if isinstance(value, str):
            try:
                return json.loads(value)
            except ValueError as exc:
                raise ValueError("adjustments must be a JSON list") from exc
        return value


class SpendingParams(ViewParams):
    month: Month
    category_id: str | None = None


class TripBudgetParams(ViewParams):
    trip_id: str = Field(description="an id from an earlier tool result")


class TripPlanParams(ViewParams):
    trip_id: str = Field(description="an id from an earlier tool result")


class EntryParams(ViewParams):
    transaction_id: str = Field(description="the id of a transaction the user logged")


class DayParams(ViewParams):
    day: date | None = Field(None, description="YYYY-MM-DD; today when left out")


class WorkoutParams(ViewParams):
    state: Literal["suggested", "open"] = "open"
    suggestion_id: str | None = Field(
        None, description="With state suggested: the id of the suggestion the card shows"
    )


class RecordsParams(ViewParams):
    exercise: str | None = Field(None, description="an exercise id; every lift when left out")


# --- summaries --------------------------------------------------------------------------


def _money(value: Money | None) -> dict[str, str] | None:
    """Money as the web API sends it, to the currency's minor units."""
    if value is None:
        return None
    shown = value.amount.quantize(Decimal(1).scaleb(-minor_units(value.currency)))
    return {"amount": str(shown), "currency": value.currency}


def _whole(value: Decimal) -> str:
    return str(value.quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _one(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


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
                "left": _money(s.remaining),  # negative when over
                "percent": s.percent,
            }
            for s in used[:SUMMARY_ROWS]
        ],
    }


def _spending_summary(result: HomeSummary) -> Summary:
    return {
        "spent": _money(result.out.total),
        "count": result.out.count,
        "categories": [
            {"name": c.category_name or "Uncategorised", "total": _money(c.total)}
            for c in result.spending_by_category[:SUMMARY_ROWS]
        ],
    }


def _trip_summary(result: TripView) -> Summary:
    spending = result.spending
    return {
        "budget": _money(result.trip.budget),
        "spent": _money(spending.spent),
        "left": _money(spending.left),
        "percent": spending.percent,
        "to_spend": _money(result.to_spend),
    }


@dataclass(frozen=True, slots=True)
class TripPlan:
    """What ``travel.trip_plan`` is built from: the trip as the user may see it (a member's
    has no money in it), its itinerary, today in the user's zone, and who shared it."""

    trip: Trip
    bookings: Sequence[Booking]
    today: date
    shared_by: str | None = None


PLAN_DAYS = 3  # how many days a plan summary names
PLAN_ITEMS = 4  # and how many entries of each


def _plan_item(b: Booking, day: date) -> str:
    # A hotel's check-in time is a convention, not something the user planned: no time.
    at = None if b.draft.kind is BookingKind.HOTEL else itinerary.time_on(b, day)
    return f"{at:%H:%M} {b.draft.title}" if at else b.draft.title


def _trip_plan_summary(result: TripPlan) -> Summary:
    trip = result.trip
    days = itinerary.days_of(result.bookings)
    if result.today <= trip.end:
        days = [d for d in days if d >= result.today] or days  # under way or upcoming
    return {
        "destination": trip.destination,
        "start": trip.start.isoformat(),
        "end": trip.end.isoformat(),
        "days": (trip.end - trip.start).days + 1,
        "planned": sum(1 for b in result.bookings if b.scheduled),
        "todos_open": sum(1 for t in trip.todos if not t.done),
        "next": [
            {
                "day": day.isoformat(),
                "items": [
                    _plan_item(b, day) for b in itinerary.on_day(result.bookings, day)[:PLAN_ITEMS]
                ],
            }
            for day in days[:PLAN_DAYS]
        ],
        "shared_by": result.shared_by,
    }


def _movers(result: Valuation) -> list[dict[str, Any]]:
    """The holdings that moved most in the last session, biggest first: symbol, the move in
    percent and the latest price (in the stock's own currency). Only holdings that have both a
    price and a day before it to compare with; a flat day has none."""
    moved: list[tuple[str, Decimal, Money]] = [
        (r.holding.position.symbol, r.valued.day_percent, r.valued.price)
        for r in result.rows
        if r.valued is not None and r.valued.day_percent
    ]
    moved.sort(key=lambda m: abs(m[1]), reverse=True)
    return [
        {"symbol": symbol, "change_pct": str(pct), "price": _money(price)}
        for symbol, pct, price in moved[:SUMMARY_ROWS]
    ]


def _portfolio_summary(result: Valuation) -> Summary:
    return {
        "holdings": len(result.rows),
        "value": _money(result.value),
        "cost": _money(result.cost),
        "gain": _money(result.gain),
        "day_change": _money(result.day_change),
        "as_of": result.as_of.isoformat() if result.as_of else None,
        "movers": _movers(result),
    }


@dataclass(frozen=True, slots=True)
class EntryFacts:
    """What ``finance.entry`` is built from: one of the user's transactions, the name of its
    category, the shares it was split into, and how many days ago it was (in their time zone)."""

    transaction: Transaction
    category: str | None
    shares: Sequence[Split]
    days_ago: int
    day: date


def _entry_summary(result: EntryFacts) -> Summary:
    tx = result.transaction
    undone = tx.is_deleted
    return {
        "id": str(tx.id),
        "merchant": tx.counterparty or None,
        "note": tx.notes or None,
        "category": result.category,
        "amount": _money(tx.amount),
        "direction": tx.direction.value,
        "date": result.day.isoformat(),
        "days_ago": result.days_ago,
        "split": None
        if not result.shares
        else {
            "people": [s.participant_name for s in result.shares],
            "owed": [{"name": s.participant_name, "share": _money(s.share)} for s in result.shares],
        },
        "undone": undone,
        "undoable": not undone,
    }


@dataclass(frozen=True, slots=True)
class DayFacts:
    """What ``health.today`` is built from: the day's food and, if there is one, its workout."""

    food: DaySummary
    workout: Today | None = None


def _today_summary(result: DayFacts) -> Summary:
    food = result.food
    out: Summary = {"day": food.day.isoformat(), "meals": len(food.entries)}
    if not food.hidden:  # numbers-free mode: foods and meal names only
        out["kcal"] = _whole(food.totals.point.kcal)
        out["protein_g"] = _whole(food.totals.point.protein_g)
        if food.targets is not None:
            out["kcal_target"] = _whole(food.targets.kcal)
        # Whether the card says these are Nexus's AI's estimates.
        out["estimated"] = any(i.source_detail == SOURCE_AI for e in food.entries for i in e.items)
    if result.workout is not None:
        out["workout"] = _workout_summary(result.workout)
    return out


def _weight_summary(result: WeightOverview) -> Summary:
    out: Summary = {"hidden": result.hidden, "trend_words": result.trend_words}
    if result.hidden:  # numbers-free mode: no weights, only the direction in words
        return out
    out["trend_kg"] = None if result.trend_kg is None else _one(result.trend_kg)
    out["kg_a_week"] = None if result.rate is None else _one(result.rate[0])
    out["weigh_ins"] = len(result.points)
    return out


def _workout_summary(result: Today | WorkoutSuggestion) -> Summary:
    if isinstance(result, WorkoutSuggestion):
        return {
            "state": "suggested",
            "focus": result.focus,
            "exercises": len(result.slots),
            "minutes": result.minutes,
        }
    if result.in_progress is not None:
        return {"state": "open", "started_at": result.in_progress.started_at.isoformat()}
    if result.routine is not None:
        return {
            "state": "planned",
            "routine": result.routine.name,
            "exercises": len(result.routine.slots),
        }
    return {"state": "rest"}


def _heaviest(record: Records) -> str | None:
    best = record.heaviest
    return None if best is None else _one(best.weight_kg or Decimal(0))


def _records_summary(result: Records | Sequence[Records]) -> Summary:
    rows = [result] if isinstance(result, Records) else list(result)
    return {
        "records": [
            {
                "exercise": r.exercise.name,
                "heaviest_kg": None
                if r.heaviest is None
                else _one(r.heaviest.weight_kg or Decimal(0)),
                "e1rm_kg": None if r.e1rm_kg is None else _one(r.e1rm_kg),
                "sessions": r.sessions,
            }
            for r in rows[:SUMMARY_ROWS]
        ]
    }


# --- captions ---------------------------------------------------------------------------


def month_label(month: str) -> str:
    return f"{date.fromisoformat(month + '-01'):%B %Y}"


def _adjusted(a: Adjustment) -> str:
    """ "2,000 for the sofa" for a purchase (negative), "+4,000 carry-over" for money."""
    text = a.amount.strip().replace(",", "")
    try:
        value = Decimal(text)
    except ArithmeticError:  # a written sum like "4000 + 798": shown as typed
        return f"{a.amount.strip()} {a.label}".strip()
    shown = f"{abs(value):,}"
    if value < 0:
        return f"{shown} for {a.label}" if a.label else shown
    return f"+{shown} {a.label}".strip()


def _outlook_caption(p: OutlookParams) -> str:
    base = f"Your outlook for {month_label(p.month)}"
    return base + (", with " + " and ".join(_adjusted(a) for a in p.adjustments)) * bool(
        p.adjustments
    )


def _day_label(day: date | None) -> str:
    return "" if day is None else f", {day.day} {day:%b}"


# --- the catalog ------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ShowText:
    """How the ``show`` tool brings a view up: the one line Prime says, the label of the
    button that opens it, and where it is in the app when there is no link to give."""

    line: str
    button: str
    where: str


@dataclass(frozen=True, slots=True)
class ViewSpec:
    """One view. ``description`` is for the model. ``key`` gives the stable view id from the
    params (the same id again updates the card in place). ``summary`` gives the headline
    figures from the use case's result. ``tools`` are the tools whose answers open it."""

    name: ViewKind
    description: str
    params: type[ViewParams]
    path: str  # a route of the web app
    caption: Callable[[Any], str]
    summary: Callable[[Any], Summary | None]
    status: ViewStatus
    tools: tuple[str, ...] = ()
    show: ShowText | None = None
    # Views this one makes redundant: when both come from the safety net in one turn, the
    # superseded one is dropped (a view Prime chose with ``present`` never is).
    supersedes: tuple[ViewKind, ...] = ()
    key: Callable[[Any], str] = field(default=lambda _: "")
    version: int = VERSION
    capabilities: Capabilities = field(default_factory=Capabilities)

    def view_id(self, params: ViewParams) -> str:
        return self.key(params) or self.name.value

    def validate(self, raw: Mapping[str, object]) -> ViewParams:
        """The params, checked; raises ``pydantic.ValidationError`` when they don't fit."""
        return self.params.model_validate(dict(raw))


def _nothing(_: object) -> None:
    return None


_SPECS: tuple[ViewSpec, ...] = (
    ViewSpec(
        ViewKind.MONTH_OUTLOOK,
        "The month at a glance: money in and out so far, the bills and pay still to come, "
        "and what should be left at the end. Use it for how a month is going.",
        OutlookParams,
        "/accounting",
        _outlook_caption,
        _outlook_summary,
        ViewStatus.LIVE,
        ("month_outlook",),
        ShowText("Here's your month.", "Open month outlook", "Finance, under Overview"),
    ),
    ViewSpec(
        ViewKind.ENTRY,
        "One entry the user just logged: the merchant, category, amount and date, with its own "
        "Undo. It opens by itself when an expense is logged, so never present it.",
        EntryParams,
        "/accounting/ledger",
        lambda _: "Logged entry",
        _entry_summary,
        ViewStatus.LIVE,
        ("log_expense",),
        key=lambda p: f"{ViewKind.ENTRY.value}:{p.transaction_id}",
    ),
    ViewSpec(
        ViewKind.BUDGETS,
        "Each budget for a month with what is spent against it. Use it for how the user's "
        "budgets stand.",
        MonthParams,
        "/accounting/budgets",
        lambda p: f"Your budgets for {month_label(p.month)}",
        _budgets_summary,
        ViewStatus.LIVE,
        ("list_budgets",),
        ShowText("Here are your budgets.", "Open budgets", "Finance, under Budgets"),
        supersedes=(ViewKind.MONTH_OUTLOOK,),
    ),
    ViewSpec(
        ViewKind.SPENDING,
        "Where the money went in a month, by category. Use it for questions about spending "
        "patterns and what was spent on something.",
        SpendingParams,
        "/accounting",
        lambda p: f"Where your money went in {month_label(p.month)}",
        _spending_summary,
        ViewStatus.LIVE,
        ("query_ledger",),
    ),
    ViewSpec(
        ViewKind.TRANSACTIONS,
        "The ledger filtered by dates, direction, category or text. Planned: the spending "
        "view answers these for now.",
        NoParams,
        "/accounting/transactions",
        lambda _: "Your transactions",
        _nothing,
        ViewStatus.PLANNED,
    ),
    ViewSpec(
        ViewKind.AFFORDABILITY,
        "Whether a purchase or a trip fits a month. Planned: the month outlook answers "
        "'can I afford ...' for now.",
        MonthParams,
        "/accounting",
        lambda p: f"Can you afford it in {month_label(p.month)}",
        _nothing,
        ViewStatus.PLANNED,
    ),
    # trip_status answers plan and money questions alike, so it opens nothing on its own and
    # Prime picks the card with ``present``.
    ViewSpec(
        ViewKind.TRIP_BUDGET,
        "One trip's money: its budget, what is spent and booked, and what is left. Use it "
        "for how a trip's spending is going.",
        TripBudgetParams,
        "/travel",
        lambda _: "Your trip's budget",
        _trip_summary,
        ViewStatus.LIVE,
        key=lambda p: f"{ViewKind.TRIP_BUDGET.value}:{p.trip_id}",
    ),
    ViewSpec(
        ViewKind.TRIP_PLAN,
        "One trip's plan: its dates and what is planned on each day, and open to-dos. Use it "
        "for what is planned on a trip or its itinerary.",
        TripPlanParams,
        "/travel",
        lambda _: "Your trip plan",  # a caption is built from the params, not the result
        _trip_plan_summary,
        ViewStatus.LIVE,
        key=lambda p: f"{ViewKind.TRIP_PLAN.value}:{p.trip_id}",
    ),
    ViewSpec(
        ViewKind.TRIPS,
        "The list of the user's trips.",
        NoParams,
        "/travel",
        lambda _: "Your trips",
        _nothing,
        ViewStatus.LIVE,
        (),
        ShowText("Here are your trips.", "Open trips", "Travel"),
    ),
    ViewSpec(
        ViewKind.PORTFOLIO,
        "The user's stock holdings with value and gain or loss. Use it for how the "
        "portfolio is doing.",
        NoParams,
        "/investment",
        lambda _: "Your portfolio",
        _portfolio_summary,
        ViewStatus.LIVE,
        ("show_portfolio",),
        ShowText("Here's your portfolio.", "Open portfolio", "Investments"),
    ),
    ViewSpec(
        ViewKind.TODAY,
        "The user's day in Health: what they ate and the workout of the day. Use it after a "
        "meal is logged and for what they ate today.",
        DayParams,
        "/health",
        lambda p: f"Your day{_day_label(p.day)}",
        _today_summary,
        ViewStatus.LIVE,
        ("food_today", "log_food", "log_photo_meal"),
        ShowText("Here's your day.", "Open Today", "Health, under Today"),
        supersedes=(ViewKind.WORKOUT,),  # the day already carries the workout
    ),
    ViewSpec(
        ViewKind.WEIGHT_TREND,
        "The user's weight trend over time. Use it for 'how is my weight going' and after a "
        "weigh-in. Wellness only: it shows the trend, never what it means.",
        NoParams,
        "/health",
        lambda _: "Your weight trend",
        _weight_summary,
        ViewStatus.LIVE,
        ("log_weight",),
        ShowText("Here's your weight trend.", "Open weight trend", "Health, under Today"),
    ),
    ViewSpec(
        ViewKind.WORKOUT,
        "A workout: the one Prime suggested for today, or the one open now. Use it for "
        "'what should I train', today's routine and while sets are being logged.",
        WorkoutParams,
        "/health/gym",
        lambda p: "Your suggested workout" if p.state == "suggested" else "Your workout",
        _workout_summary,
        ViewStatus.LIVE,
        ("todays_workout", "suggest_workout", "log_sets", "finish_workout"),
        ShowText("Here's your workout.", "Open workout", "Health, under Gym"),
    ),
    ViewSpec(
        ViewKind.RECORDS,
        "The user's best lifts: heaviest weight, estimated one-rep max, sessions. Use it for "
        "'what's my bench PR'.",
        RecordsParams,
        "/health/gym/history",
        lambda _: "Your records",
        _records_summary,
        ViewStatus.LIVE,
        ("personal_records",),
        ShowText("Here are your records.", "Open records", "Health, under Gym"),
    ),
)

CATALOG: dict[ViewKind, ViewSpec] = {spec.name: spec for spec in (*_SPECS, *build_stage_specs())}


# The tools that open a view, and the view each opens (derived from the specs above).
SURFACING: dict[str, ViewKind] = {t: spec.name for spec in _SPECS for t in spec.tools}

# Every other tool. Writes open nothing unless a spec says so; neither do lookups, the
# calculator, a currency check, the tools that read something no view shows yet, and
# ``show`` and ``present`` (they name their view themselves: see ``surfaced``).
# ``spending_summary`` is a supporting lookup the model adds to other answers, so it opens
# nothing.
NON_SURFACING = frozenset(
    {
        "present",
        "add_bill", "add_category", "add_to_itinerary", "add_to_trip", "add_trip_cover",
        "add_trip_todo", "add_wallet", "answer_email", "apply_adjustments", "calculate",
        "cash_flow", "change_itinerary_entry", "change_memory", "combine_duplicate_transactions",
        "connect_email", "correct_food", "create_trip", "delete_category", "delete_transaction",
        "delete_trip",
        "delete_wallet", "draft_training_plan", "edit_transaction", "email_status",
        "energy_estimate", "explain_category", "find_duplicates", "find_exercise", "find_ideas",
        "find_likely_moves", "find_memories", "find_places", "find_transactions",
        "flight_prices", "flight_status", "forward_email", "get_directions",
        "keep_plan_fresh", "label_trip_day", "last_time", "list_bills", "list_categories",
        "list_category_rules", "list_ious", "list_split_habits", "list_subscriptions",
        "list_trips", "list_wallets", "load_skill", "log_move",
        "log_receipt_expense", "mark_as_move", "mark_bill_paid", "merge_category",
        "money_history", "place_info", "plan_record", "product_prices",
        "read_page",
        "record_income", "record_trade", "remove_bill", "remove_budget", "remove_category_rule",
        "remove_from_itinerary", "remove_from_trip", "remove_pay_schedule",
        "remove_split_habit", "rename_category", "research_plan", "research_to_trip",
        "research_trip", "restore_transaction", "set_budget", "set_category_rule",
        "set_market_alerts", "set_pay_schedule", "set_quiet_hours", "set_split_habit",
        "set_timezone",
        "set_usual_card", "set_usual_salary", "set_voice", "settle_up", "show",
        "show_dividends", "show_pay_schedule", "show_plan", "show_voice", "show_watchlist",
        "snooze_bill", "spending_summary", "split_bill", "split_trip_costs", "stock_levels",
        "suggest_adjustments",
        "test_email_setup", "they_paid", "trade_history", "transaction_updates",
        "trip_status", "undo_last_change", "undo_last_meal", "undo_last_set", "unwatch_stock",
        "update_health_profile", "update_trip", "update_wallet", "watch_stock", "web_search",
        "weekly_volume", "what_moved_today", "workout_history",
        "close_space", "list_spaces", "make_space", "read_space", "update_space",
        "update_space_items",
    }
)  # fmt: skip


def is_classified(tool: str) -> bool:
    """Whether the catalog has decided about this tool (opens a view, or none)."""
    return tool in SURFACING or tool in NON_SURFACING


def surfaced(tool: str, args: Mapping[str, object] | None = None) -> ViewKind | None:
    """The view a call to ``tool`` opens: its mapping (``query_ledger`` only when grouped by
    category and not narrowed to a card: any other ledger question has no view yet), or for
    ``show`` and ``present`` the view they name. None when it opens nothing (or the view it
    names isn't in the catalog)."""
    if tool == "query_ledger":  # only an answer grouped by category is "where the money went"
        # The page has no card filter: with one, its figures would not be the answer's.
        asked = args or {}
        return (
            SURFACING[tool]
            if asked.get("group_by") == "category" and not asked.get("paid_with")
            else None
        )
    if tool in {"show", "present"}:
        try:
            kind = ViewKind(str((args or {}).get("view")))
        except ValueError:
            return None
        return kind if on_surface(CATALOG[kind], Surface.CARD) else None
    return SURFACING.get(tool)


def live(view: ViewKind) -> bool:
    return CATALOG[view].status is ViewStatus.LIVE
