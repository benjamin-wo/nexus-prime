"""The view catalog (ADR 0002): which tool opens which view, what its params say, and the
headline figures its summary carries. Every name and figure here is made up."""

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

import pytest
from pydantic import ValidationError

from nexus.agent import progress, views
from nexus.agent.skills import SkillLibrary
from nexus.agent.tools import build_tools
from nexus.agent.views import (
    CATALOG,
    NON_SURFACING,
    PRESENT,
    SURFACING,
    VERSION,
    MonthParams,
    SpendingParams,
    TransactionsParams,
    TripBudgetParams,
    ViewKind,
    ViewRef,
    ViewStatus,
    budgets_view,
    month_outlook_view,
    opened_by,
    period_label,
    transactions_view,
    trip_budget_view,
)
from nexus.application.budgets import BudgetStatus
from nexus.application.ports import Page
from nexus.domain.ledger import UserId
from nexus.domain.money import Money
from nexus.domain.planning import Budget

EN = "\N{EN DASH}"  # a range: 1-31 Oct
TODAY = date(2026, 11, 15)
TRIP = UUID("6f1f4a52-5c0e-4a53-9a43-1d3f2b7c9e10")
CATEGORY = UUID("0b8e5c3d-7a41-4f6b-8d52-9c1e3a7f4b20")
USER = UserId(UUID("1d2c3b4a-0000-4000-8000-000000000001"))


def sgd(amount: str) -> Money:
    return Money(Decimal(amount), "SGD")


def json(amount: str) -> dict[str, str]:
    return {"amount": amount, "currency": "SGD"}


# --- the catalog ----------------------------------------------------------------------------


def test_every_tool_is_classified_exactly_once() -> None:
    tools = set(build_tools(SkillLibrary.load().body))
    unclassified = tools - set(SURFACING) - NON_SURFACING - {PRESENT}
    assert not unclassified, f"decide whether these open a view: {sorted(unclassified)}"
    assert not set(SURFACING) & NON_SURFACING, "a tool is both surfacing and not"
    assert PRESENT not in set(SURFACING) | NON_SURFACING, "present is a class of its own"


def test_the_catalog_names_no_tool_that_does_not_exist() -> None:
    tools = set(build_tools(SkillLibrary.load().body))
    assert not (set(SURFACING) | NON_SURFACING | {PRESENT}) - tools


def test_present_may_open_any_live_view_and_no_other() -> None:
    assert views.is_classified(PRESENT)
    assert opened_by(PRESENT, month_outlook_view(date(2026, 11, 1)))
    assert opened_by(PRESENT, trip_budget_view(TRIP, "Japan"))
    spending = ViewRef(ViewKind.SPENDING, SpendingParams(month="2026-11"), "your spending")
    assert not opened_by(PRESENT, spending)


def test_the_views_and_their_tools() -> None:
    assert SURFACING == {
        "month_outlook": ViewKind.MONTH_OUTLOOK,
        "list_budgets": ViewKind.BUDGETS,
        "find_transactions": ViewKind.TRANSACTIONS,
        "query_ledger": ViewKind.TRANSACTIONS,
        "trip_status": ViewKind.TRIP_BUDGET,
    }
    assert {k.value for k in ViewKind} == {
        "finance.month_outlook",
        "finance.budgets",
        "finance.transactions",
        "travel.trip_budget",
        "finance.spending",
        "finance.affordability",
    }
    assert VERSION == 1


def test_every_view_has_a_spec_and_only_the_four_are_live() -> None:
    assert set(CATALOG) == set(ViewKind)
    for kind, spec in CATALOG.items():
        assert spec.name is kind
        assert spec.description.strip()
        assert spec.version == VERSION
    live = {k for k, s in CATALOG.items() if s.status is ViewStatus.LIVE}
    assert live == set(SURFACING.values())
    assert CATALOG[ViewKind.SPENDING].status is ViewStatus.PLANNED
    assert CATALOG[ViewKind.AFFORDABILITY].status is ViewStatus.PLANNED


def test_writes_and_lookups_open_nothing() -> None:
    for tool in ("log_expense", "set_budget", "create_trip", "calculate", "web_search"):
        assert tool in NON_SURFACING
        assert views.is_classified(tool)
    assert not views.is_classified("some_new_tool")


def test_a_tool_may_only_open_the_view_the_catalog_gives_it() -> None:
    outlook = month_outlook_view(date(2026, 11, 1))
    assert opened_by("month_outlook", outlook)
    assert not opened_by("list_budgets", outlook)
    assert not opened_by("log_expense", outlook)
    ledger = transactions_view(today=TODAY)
    assert ledger is not None
    assert opened_by("find_transactions", ledger) and opened_by("query_ledger", ledger)


def test_a_planned_view_is_never_opened(monkeypatch: pytest.MonkeyPatch) -> None:
    spending = ViewRef(ViewKind.SPENDING, SpendingParams(month="2026-11"), "your spending")
    monkeypatch.setitem(SURFACING, "spending_summary", ViewKind.SPENDING)
    assert not opened_by("spending_summary", spending)


# --- params ---------------------------------------------------------------------------------


def test_params_are_checked_against_the_spec() -> None:
    month = CATALOG[ViewKind.MONTH_OUTLOOK]
    assert month.validate({"month": "2026-11"}) == MonthParams(month="2026-11")
    for bad in ({"month": "2026-13"}, {"month": "November"}, {}):
        with pytest.raises(ValidationError):
            month.validate(bad)
    trip = CATALOG[ViewKind.TRIP_BUDGET]
    assert trip.validate({"trip_id": str(TRIP)}) == TripBudgetParams(trip_id=TRIP)
    with pytest.raises(ValidationError):
        trip.validate({"trip_id": "Japan"})  # the resolved id, never the name


def test_params_never_carry_a_user_id_or_anything_else_unnamed() -> None:
    for kind, spec in CATALOG.items():
        assert "user_id" not in spec.params.model_fields, kind
    with pytest.raises(ValidationError):
        CATALOG[ViewKind.BUDGETS].validate({"month": "2026-11", "user_id": str(USER)})
    with pytest.raises(ValidationError):
        CATALOG[ViewKind.TRANSACTIONS].validate({"direction": "sideways"})
    with pytest.raises(ValidationError):
        CATALOG[ViewKind.TRANSACTIONS].validate({"search": "x" * 101})


def test_a_view_takes_only_its_own_params() -> None:
    with pytest.raises(TypeError):
        ViewRef(ViewKind.TRIP_BUDGET, MonthParams(month="2026-11"), "a trip")


def test_the_key_is_the_name_unless_the_view_has_an_entity() -> None:
    assert CATALOG[ViewKind.BUDGETS].key(MonthParams(month="2026-10")) == "finance.budgets"
    assert CATALOG[ViewKind.TRANSACTIONS].key(TransactionsParams()) == "finance.transactions"
    trip = CATALOG[ViewKind.TRIP_BUDGET].key(TripBudgetParams(trip_id=TRIP))
    assert trip == f"travel.trip_budget:{TRIP}"


# --- params and topics ----------------------------------------------------------------------


def test_month_outlook_params_and_topic() -> None:
    view = month_outlook_view(date(2026, 11, 1))
    assert view.view is ViewKind.MONTH_OUTLOOK
    assert view.query == {"month": "2026-11"}
    assert view.view_id == "finance.month_outlook"
    assert view.topic == "your outlook for November 2026"
    assert view.summary is None  # nothing to summarise without the tool's result


def test_budgets_params_and_topic() -> None:
    view = budgets_view(date(2026, 11, 15))  # any day of the month
    assert view.query == {"month": "2026-11"}
    assert view.view_id == "finance.budgets"
    assert view.topic == "your budgets for November 2026"


def test_a_trip_view_is_keyed_by_the_resolved_trip_id() -> None:
    view = trip_budget_view(TRIP, "Japan")
    assert view.query == {"trip_id": str(TRIP)}
    assert view.view_id == f"travel.trip_budget:{TRIP}"
    assert view.topic == "the Japan trip's money"


def test_transactions_params_are_named_as_the_web_endpoint_names_them() -> None:
    view = transactions_view(
        today=TODAY,
        start=date(2026, 10, 1),
        end=date(2026, 10, 31),
        direction="out",
        category_id=CATEGORY,
        category_name="Dining Out",
        search="grab",
        source="photo",
        include_deleted=True,
    )
    assert view is not None
    assert view.query == {
        "direction": "out",
        "start": "2026-10-01",
        "end": "2026-10-31",
        "category_id": str(CATEGORY),
        "search": "grab",
        "source": "photo",
        "include_deleted": True,
    }
    assert view.view_id == "finance.transactions"
    assert view.topic == f"Dining Out, “grab”, 1{EN}31 Oct"


def test_transactions_params_include_only_what_applies() -> None:
    view = transactions_view(today=TODAY)
    assert view is not None
    assert view.query == {}
    assert view.topic == "Transactions"
    only_dates = transactions_view(today=TODAY, start=date(2026, 11, 1), end=date(2026, 11, 15))
    assert only_dates is not None
    assert only_dates.query == {"start": "2026-11-01", "end": "2026-11-15"}
    assert "user_id" not in only_dates.query


def test_the_transactions_topic_reads_like_the_example() -> None:
    view = transactions_view(
        today=TODAY,
        start=date(2026, 10, 1),
        end=date(2026, 10, 31),
        direction="out",
        category_id=CATEGORY,
        category_name="Dining Out",
    )
    assert view is not None
    assert view.topic == f"Dining Out, 1{EN}31 Oct"


def test_the_transactions_topic_names_the_direction_when_nothing_else_does() -> None:
    spent = transactions_view(today=TODAY, direction="out", start=date(2026, 11, 1))
    assert spent is not None and spent.topic == "Spending, from 1 Nov"
    got = transactions_view(today=TODAY, direction="in", category_name="Salary")
    assert got is not None and got.topic == "Money in, Salary"
    moved = transactions_view(today=TODAY, direction="move")
    assert moved is not None and moved.topic == "Transfers"
    none = transactions_view(today=TODAY, uncategorized=True, direction="out")
    assert none is not None and none.query == {"direction": "out", "uncategorized": True}
    assert none.topic == "Uncategorised"


def test_a_search_the_endpoint_would_refuse_opens_no_view() -> None:
    assert transactions_view(today=TODAY, search="x" * 101) is None
    assert transactions_view(today=TODAY, search="x" * 100) is not None
    blank = transactions_view(today=TODAY, search="   ")
    assert blank is not None and "search" not in blank.query


@pytest.mark.parametrize(
    ("start", "end", "label"),
    [
        (None, None, None),
        (date(2026, 10, 1), date(2026, 10, 31), f"1{EN}31 Oct"),
        (date(2026, 10, 3), date(2026, 10, 3), "3 Oct"),
        (date(2026, 9, 28), date(2026, 10, 3), f"28 Sep {EN} 3 Oct"),
        (date(2026, 11, 1), None, "from 1 Nov"),
        (None, date(2026, 10, 31), "to 31 Oct"),
        (date(2025, 10, 1), date(2025, 10, 31), f"1{EN}31 Oct 2025"),
        (date(2025, 12, 28), date(2026, 1, 3), f"28 Dec 2025 {EN} 3 Jan 2026"),
    ],
)
def test_a_period_in_few_words(start: date | None, end: date | None, label: str | None) -> None:
    assert period_label(start, end, TODAY) == label


# --- summaries ------------------------------------------------------------------------------


def status(name: str, spent: str, limit: str) -> BudgetStatus:
    made = datetime(2026, 1, 1, tzinfo=UTC)
    budget = Budget(UUID(int=len(name)), USER, None, sgd(limit), made, made)
    return BudgetStatus(budget, name, sgd(spent), [])


def test_the_outlook_summary_is_its_headline_figures() -> None:
    outlook = SimpleNamespace(
        status="current",
        received=sgd("5000.00"),
        spent=sgd("2100.50"),
        overall=sgd("1400.00"),
        headroom=sgd("1400.00"),
        shortfall=sgd("0.00"),
    )
    view = month_outlook_view(date(2026, 11, 1), outlook)  # type: ignore[arg-type]
    assert view.summary == {
        "status": "current",
        "received": json("5000.00"),
        "spent": json("2100.50"),
        "overall": json("1400.00"),
        "headroom": json("1400.00"),
        "shortfall": json("0.00"),
    }


def test_the_budgets_summary_names_the_most_used_first() -> None:
    statuses = [
        status("Groceries", "200.00", "600.00"),
        status("Dining Out", "450.00", "400.00"),
        *(status("x" * n, "1.00", "100.00") for n in range(1, 6)),
    ]
    summary = budgets_view(date(2026, 11, 1), statuses).summary
    assert summary is not None
    assert (summary["count"], summary["over"]) == (7, 1)
    assert len(summary["budgets"]) == views.SUMMARY_BUDGETS
    assert summary["budgets"][0] == {
        "name": "Dining Out",
        "spent": json("450.00"),
        "limit": json("400.00"),
        "percent": 112,
    }
    assert summary["budgets"][1]["name"] == "Groceries"
    empty = budgets_view(date(2026, 11, 1), []).summary
    assert empty == {"count": 0, "over": 0, "budgets": []}


def test_the_transactions_summary_counts_a_search_and_totals_a_question() -> None:
    found = transactions_view(today=TODAY, result=Page([], 42))
    assert found is not None and found.summary == {"count": 42}
    figures = SimpleNamespace(count=12, total=sgd("318.40"), truncated=False)
    asked = transactions_view(today=TODAY, direction="out", result=figures)  # type: ignore[arg-type]
    assert asked is not None
    assert asked.summary == {"count": 12, "total": json("318.40"), "truncated": False}


def test_the_trip_summary_is_its_money() -> None:
    trip = SimpleNamespace(
        trip=SimpleNamespace(budget=sgd("3000.00")),
        spending=SimpleNamespace(spent=sgd("1200.00"), left=sgd("1800.00"), percent=40),
        to_spend=sgd("1500.00"),
    )
    view = trip_budget_view(TRIP, "Japan", trip)  # type: ignore[arg-type]
    assert view.summary == {
        "budget": json("3000.00"),
        "spent": json("1200.00"),
        "left": json("1800.00"),
        "percent": 40,
        "to_spend": json("1500.00"),
    }
    no_budget = SimpleNamespace(
        trip=SimpleNamespace(budget=None),
        spending=SimpleNamespace(spent=sgd("80.00"), left=None, percent=None),
        to_spend=None,
    )
    bare = trip_budget_view(TRIP, "Japan", no_budget).summary  # type: ignore[arg-type]
    assert bare == {
        "budget": None,
        "spent": json("80.00"),
        "left": None,
        "percent": None,
        "to_spend": None,
    }


def test_a_planned_view_has_no_summary_yet() -> None:
    assert CATALOG[ViewKind.SPENDING].summary(object()) is None
    assert CATALOG[ViewKind.AFFORDABILITY].summary(object()) is None


# --- the event ------------------------------------------------------------------------------


def test_the_event_body() -> None:
    as_of = datetime(2026, 11, 15, 6, 2, tzinfo=UTC)
    body = trip_budget_view(TRIP, "Japan").event("web:abc:1", as_of)
    assert body == {
        "view_id": f"travel.trip_budget:{TRIP}",
        "view": "travel.trip_budget",
        "version": 1,
        "params": {"trip_id": str(TRIP)},
        "focus": True,
        "topic": "the Japan trip's money",
        "as_of": "2026-11-15T06:02:00+00:00",
        "summary": None,
        "message_id": "web:abc:1",
    }


def test_the_event_copies_its_params_and_summary() -> None:
    view = budgets_view(date(2026, 11, 1), [status("Groceries", "200.00", "600.00")])
    body = view.event("ref", datetime(2026, 11, 15, tzinfo=UTC))
    body["params"]["month"] = "2000-01"
    body["summary"]["budgets"][0]["name"] = "Changed"
    assert view.query == {"month": "2026-11"}
    assert view.summary is not None and view.summary["budgets"][0]["name"] == "Groceries"


# --- the view sink --------------------------------------------------------------------------


async def test_a_view_sink_hears_the_views_of_the_turn_it_watches() -> None:
    heard: list[ViewRef] = []

    async def sink(view: ViewRef) -> None:
        heard.append(view)

    view = budgets_view(date(2026, 11, 1))
    await progress.report_view(view)  # no sink: nothing happens
    with progress.watching(None, views=sink):
        await progress.report_view(view)
    await progress.report_view(view)  # the turn is over
    assert heard == [view]


async def test_a_view_sink_that_breaks_does_not_stop_the_turn() -> None:
    async def broken(view: ViewRef) -> None:
        raise RuntimeError("the screen is gone")

    with progress.watching(None, views=broken):
        await progress.report_view(budgets_view(date(2026, 11, 1)))
