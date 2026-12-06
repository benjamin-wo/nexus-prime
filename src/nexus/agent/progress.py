"""What a chat turn is doing, for a screen that shows it, and a way to stop it early.

A turn reports each tool as it starts and finishes, as a short plain label ("Logging the
expense"). The label comes from the tool's name alone: never from its arguments or results,
so it can't carry an id, an amount or someone's name. The channel that wants the steps
passes a sink to ``AgentService.handle_text``; the graph reports to whichever sink the
running turn has (a context variable, so the graph's own state and replies are untouched).
With no sink, reporting does nothing: Telegram and every other caller never notice.

Views (ADR 0002) go the same way, on a sink of their own: a tool that answered reports
the views it opened, and the graph passes each to ``report_view`` once the tool is done.
``present`` (Prime choosing a view) goes the same way, and the turn keeps a note of what it
has shown (``TurnViews``): the same view twice is sent once, and ``present`` is held to its
limits. With no view sink (Telegram, or views switched off) there is no note and no view.

A stop request is read the same way: the graph asks ``stop_requested()`` between steps.
"""

import logging
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from nexus.agent.views import MAX_PRESENTED, ViewRef

log = logging.getLogger(__name__)

type StepState = Literal["running", "done"]


@dataclass(frozen=True)
class Step:
    """One thing the turn is doing: ``label`` is fit to show the user as it is."""

    label: str
    state: StepState


type StepSink = Callable[[Step], Awaitable[None]]
type ViewSink = Callable[[ViewRef], Awaitable[None]]

GENERIC = "Working on it"

# Plain words for what each tool does, in the present tense. A tool missing here is
# labelled GENERIC, never by its internal name.
LABELS: dict[str, str] = {
    # The ledger
    "log_expense": "Logging the expense",
    "log_receipt_expense": "Logging the receipt",
    "log_move": "Recording the transfer",
    "record_income": "Recording the income",
    "find_transactions": "Looking through your transactions",
    "edit_transaction": "Updating the transaction",
    "delete_transaction": "Deleting the transaction",
    "restore_transaction": "Restoring the transaction",
    "undo_last_change": "Undoing the last change",
    "find_duplicates": "Looking for duplicates",
    "combine_duplicate_transactions": "Combining the duplicates",
    "mark_as_move": "Marking it as a transfer",
    "find_likely_moves": "Looking for transfers between your accounts",
    "spending_summary": "Adding up your spending",
    "query_ledger": "Checking your ledger",
    "cash_flow": "Working out your cash flow",
    "transaction_updates": "Checking what changed",
    "what_moved_today": "Checking what moved today",
    # Categories and wallets
    "list_categories": "Checking your categories",
    "add_category": "Adding the category",
    "rename_category": "Renaming the category",
    "delete_category": "Deleting the category",
    "merge_category": "Merging the categories",
    "list_category_rules": "Checking your category rules",
    "set_category_rule": "Saving the category rule",
    "remove_category_rule": "Removing the category rule",
    "explain_category": "Working out why it was filed there",
    "list_wallets": "Checking your accounts",
    "add_wallet": "Adding the account",
    "update_wallet": "Updating the account",
    "set_usual_card": "Saving your usual card",
    "delete_wallet": "Removing the account",
    # Splitting and owing
    "split_bill": "Splitting the bill",
    "list_ious": "Checking who owes what",
    "they_paid": "Recording the payment",
    "settle_up": "Settling up",
    "set_split_habit": "Saving how you usually split",
    "list_split_habits": "Checking how you usually split",
    "remove_split_habit": "Forgetting a split habit",
    "split_trip_costs": "Splitting the trip costs",
    # Budgets, bills and pay
    "set_budget": "Setting the budget",
    "list_budgets": "Checking your budgets",
    "remove_budget": "Removing the budget",
    "add_bill": "Adding the bill",
    "list_bills": "Checking your bills",
    "mark_bill_paid": "Marking the bill as paid",
    "snooze_bill": "Snoozing the bill",
    "remove_bill": "Removing the bill",
    "list_subscriptions": "Checking your subscriptions",
    "set_pay_schedule": "Saving your pay schedule",
    "show_pay_schedule": "Checking your pay schedule",
    "remove_pay_schedule": "Removing your pay schedule",
    "set_usual_salary": "Saving your usual salary",
    # Trips
    "create_trip": "Creating the trip",
    "update_trip": "Updating the trip",
    "delete_trip": "Deleting the trip",
    "list_trips": "Checking your trips",
    "trip_status": "Checking the trip",
    "add_to_trip": "Adding to the trip",
    "remove_from_trip": "Removing from the trip",
    "add_to_itinerary": "Adding to the itinerary",
    "add_trip_todo": "Adding to the trip to-do list",
    "add_trip_cover": "Setting the trip photo",
    "change_itinerary_entry": "Changing the itinerary",
    "label_trip_day": "Labelling the day",
    "remove_from_itinerary": "Removing from the itinerary",
    "research_trip": "Researching the trip",
    "research_to_trip": "Adding what I found to the trip",
    # Looking things up
    "web_search": "Looking that up on the web",
    "find_places": "Finding places",
    "find_ideas": "Looking for ideas",
    "place_info": "Checking the place",
    "flight_prices": "Checking flight prices",
    "flight_status": "Checking the flight",
    "product_prices": "Comparing prices",
    # Investments
    "show_portfolio": "Checking your portfolio",
    "record_trade": "Recording the trade",
    "trade_history": "Looking through your trades",
    "show_dividends": "Checking your dividends",
    "stock_levels": "Checking the price levels",
    "set_market_alerts": "Setting the market alerts",
    "research_plan": "Researching your plan",
    "show_plan": "Checking your plan",
    "keep_plan_fresh": "Updating your plan",
    "plan_record": "Saving to your plan",
    "show_watchlist": "Checking your watchlist",
    "watch_stock": "Adding to your watchlist",
    "unwatch_stock": "Removing from your watchlist",
    # Email, settings, and the rest
    "answer_email": "Reading the email",
    "connect_email": "Setting up email",
    "forward_email": "Setting up email forwarding",
    "test_email_setup": "Testing your email setup",
    "email_status": "Checking your email setup",
    "set_timezone": "Saving your time zone",
    "set_voice": "Changing how I talk",
    "show_voice": "Checking how I talk",
    "load_skill": "Getting ready",
    "present": "Putting it on screen",
}


def label_for(tool: str) -> str:
    """The label to show for a tool: from the table, else a generic one. Never the name."""
    return LABELS.get(tool, GENERIC)


@dataclass
class TurnViews:
    """What one turn has put on screen so far. ``sent`` is each view id's params, focus and
    summary as last sent, so a view sent again unchanged is skipped; ``presented`` and
    ``focused`` count the ``present`` calls that were let through."""

    sent: dict[str, tuple[dict[str, Any], bool, Any]] = field(default_factory=dict)
    presented: int = 0
    focused: bool = False

    def claim(self, focus: bool) -> str | None:
        """Let one more ``present`` through, or say why not (for the model)."""
        if self.presented >= MAX_PRESENTED:
            return (
                f"you've already presented {MAX_PRESENTED} views this turn, the most a turn "
                "can show. Answer with what is on screen."
            )
        if focus and self.focused:
            return (
                "a view is already the focus this turn. Present this one with focus false, "
                "or leave it out."
            )
        self.presented += 1
        self.focused = self.focused or focus
        return None

    def fresh(self, view: ViewRef) -> ViewRef | None:
        """The view to send, or None when the turn already sent it as it is. A view
        presented after a tool opened it keeps the tool's summary (``present`` has no
        figures of its own); one whose params changed is sent again without it."""
        before = self.sent.get(view.view_id)
        if before is not None:
            params, focus, summary = before
            if view.summary is None and params == view.query:
                view = replace(view, summary=summary)
            if (params, focus, summary) == (view.query, view.focus, view.summary):
                return None
        self.sent[view.view_id] = (view.query, view.focus, view.summary)
        return view


_sink: ContextVar[StepSink | None] = ContextVar("turn_step_sink", default=None)
_view_sink: ContextVar[ViewSink | None] = ContextVar("turn_view_sink", default=None)
_turn_views: ContextVar[TurnViews | None] = ContextVar("turn_views", default=None)
_stop: ContextVar[Callable[[], bool] | None] = ContextVar("turn_stop", default=None)


@contextmanager
def watching(
    sink: StepSink | None,
    stop: Callable[[], bool] | None = None,
    views: ViewSink | None = None,
) -> Iterator[None]:
    """For the turn run inside: report its steps to ``sink``, its views to ``views`` and
    ask ``stop`` whether the user wants it ended."""
    steps = _sink.set(sink)
    shown = _view_sink.set(views)
    # A mutable note, not a value per node: LangGraph runs each node in a copy of this
    # context, and the copies must all see (and add to) the same turn's views.
    noted = _turn_views.set(TurnViews() if views is not None else None)
    stopper = _stop.set(stop)
    try:
        yield
    finally:
        _stop.reset(stopper)
        _turn_views.reset(noted)
        _view_sink.reset(shown)
        _sink.reset(steps)


def turn_views() -> TurnViews | None:
    """The running turn's views so far; None when the turn shows none (no view sink)."""
    return _turn_views.get()


async def report(tool: str, state: StepState) -> None:
    """Tell the turn's sink a tool started or finished. Never raises: a screen that can't
    be told must not stop the work."""
    sink = _sink.get()
    if sink is None:
        return
    try:
        await sink(Step(label_for(tool), state))
    except Exception:
        log.exception("could not report a step")


async def report_view(view: ViewRef) -> None:
    """Tell the turn's view sink a tool opened a view, unless the turn already sent it as
    it is. Never raises, for the same reason."""
    sink = _view_sink.get()
    if sink is None:
        return
    noted = _turn_views.get()
    if noted is not None:
        fresh = noted.fresh(view)
        if fresh is None:
            return  # already on screen as it is
        view = fresh
    try:
        await sink(view)
    except Exception:
        log.exception("could not report a view")


def stop_requested() -> bool:
    """Whether the user asked to stop the running turn."""
    stop = _stop.get()
    return stop is not None and stop()
