"""``present`` (ADR 0002): Prime puts a view from the catalog on the web screen. The catalog
checks every call; a bad one comes back to the model as an error it can fix and shows
nothing. A turn shows at most three presented views, one of them the focus, and a view a
tool already opened is sent once. Every name and figure here is made up."""

from typing import Any

import pytest
from langchain_core.messages import AIMessage, ToolMessage

from nexus.agent.service import AgentService
from nexus.agent.views import ViewRef
from nexus.domain.ledger import User
from tests.fakes import ScriptedModel, call, say, scripted
from tests.integration.conftest import UowFactory
from tests.integration.test_agent import build, only
from tests.integration.test_email import person

pytestmark = pytest.mark.integration


async def turn(
    uow: UowFactory, user: User, *steps: AIMessage, views: bool = True
) -> tuple[list[ViewRef], ScriptedModel]:
    """Run one web turn with the model's steps scripted; the views it sent, and the model."""
    model = scripted(*steps)
    heard: list[ViewRef] = []

    async def on_view(view: ViewRef) -> None:
        heard.append(view)

    service: AgentService = build(uow, model)
    only(
        await service.handle_text(user.id, "show me", "web:1:1", on_view=on_view if views else None)
    )
    return heard, model


def results(model: ScriptedModel) -> list[str]:
    """What each ``present`` call told the model, in order."""
    last = model.seen[-1]
    return [str(m.content) for m in last if isinstance(m, ToolMessage) and m.name == "present"]


def present(view: str, focus: bool = True, **params: Any) -> AIMessage:
    return call("present", view=view, params=params, focus=focus)


async def test_a_valid_call_shows_the_view(uow: UowFactory) -> None:
    user = await person(uow)
    heard, model = await turn(
        uow, user, present("finance.budgets", month="2026-09"), say("Here they are.")
    )
    assert [(v.view_id, v.query, v.focus) for v in heard] == [
        ("finance.budgets", {"month": "2026-09"}, True)
    ]
    assert heard[0].topic == "your budgets for September 2026"
    assert heard[0].summary is None  # present brings no figures
    assert results(model) == ["On screen as the focus: your budgets for September 2026."]


@pytest.mark.parametrize(
    ("view", "params", "says"),
    [
        ("finance.everything", {}, "there is no view called 'finance.everything'"),
        ("finance.affordability", {"month": "2026-09"}, "isn't available yet"),
        ("finance.budgets", {"month": "September"}, "bad params for finance.budgets"),
        ("finance.budgets", {}, "month: Field required"),
        ("travel.trip_budget", {"trip_id": "japan"}, "trip_id"),
        (
            "finance.budgets",
            {"month": "2026-09", "user_id": "00000000-0000-4000-8000-000000000002"},
            "user_id: Extra inputs are not permitted",
        ),
    ],
)
async def test_a_call_the_catalog_refuses_shows_nothing_and_says_why(
    uow: UowFactory, view: str, params: dict[str, Any], says: str
) -> None:
    user = await person(uow)
    heard, model = await turn(uow, user, present(view, **params), say("Sorry."))
    assert heard == []
    (result,) = results(model)
    assert result.startswith("Error:") and says in result
    # It names what would work, so the model can fix the call.
    assert "finance.month_outlook" in result or "It takes:" in result


async def test_a_fourth_view_in_a_turn_is_refused(uow: UowFactory) -> None:
    user = await person(uow)
    heard, model = await turn(
        uow,
        user,
        present("finance.month_outlook", month="2026-09"),
        present("finance.budgets", focus=False, month="2026-09"),
        present("finance.transactions", focus=False, direction="out"),
        present("finance.budgets", focus=False, month="2026-08"),
        say("Here."),
    )
    assert [v.view for v in heard] == [
        "finance.month_outlook",
        "finance.budgets",
        "finance.transactions",
    ]
    assert results(model)[-1].startswith("Error: you've already presented 3 views")


async def test_a_second_focus_in_a_turn_is_refused(uow: UowFactory) -> None:
    user = await person(uow)
    heard, model = await turn(
        uow,
        user,
        present("finance.month_outlook", month="2026-09"),
        present("finance.budgets", month="2026-09"),
        say("Here."),
    )
    assert [v.view for v in heard] == ["finance.month_outlook"]
    assert results(model)[-1].startswith("Error: a view is already the focus")


async def test_a_view_a_tool_opened_is_sent_once(uow: UowFactory) -> None:
    user = await person(uow)
    heard, _ = await turn(
        uow,
        user,
        call("month_outlook"),
        present("finance.month_outlook", month="2026-09"),
        say("You're on track."),
    )
    assert len(heard) == 1
    assert heard[0].view_id == "finance.month_outlook"
    assert heard[0].summary is not None  # the tool's, with its figures


async def test_presenting_a_shown_view_again_changed_resends_it_keeping_its_figures(
    uow: UowFactory,
) -> None:
    user = await person(uow)
    heard, _ = await turn(
        uow,
        user,
        call("month_outlook"),
        present("finance.month_outlook", focus=False, month="2026-09"),
        say("Here."),
    )
    assert [(v.view_id, v.focus) for v in heard] == [
        ("finance.month_outlook", True),
        ("finance.month_outlook", False),
    ]
    assert heard[1].summary == heard[0].summary  # present has no figures of its own


async def test_a_tool_after_present_still_sends_its_figures(uow: UowFactory) -> None:
    user = await person(uow)
    heard, _ = await turn(
        uow,
        user,
        present("finance.budgets", month="2026-09"),
        call("list_budgets"),
        say("None yet."),
    )
    assert [v.view_id for v in heard] == ["finance.budgets", "finance.budgets"]
    assert heard[0].summary is None and heard[1].summary is not None


async def test_with_no_screen_present_does_nothing_and_says_so(uow: UowFactory) -> None:
    user = await person(uow)
    heard, model = await turn(
        uow,
        user,
        present("finance.budgets", month="2026-09"),
        say("None yet."),
        views=False,
    )
    assert heard == []
    assert results(model) == ["Nothing to show here: this chat has no screen. Answer in words."]


async def test_present_is_offered_on_every_turn(uow: UowFactory) -> None:
    user = await person(uow)
    _, model = await turn(uow, user, say("Hi."), views=False)
    assert all("present" in names for names in model.bound)
    description = next(t for t in build_tool_list() if t["function"]["name"] == "present")[
        "function"
    ]["description"]
    for live in ("finance.month_outlook", "finance.budgets", "finance.transactions"):
        assert live in description
    assert "finance.affordability" not in description  # planned: not offered yet
    assert "month (YYYY-MM, required)" in description


def build_tool_list() -> list[dict[str, Any]]:
    from nexus.agent.skills import SkillLibrary
    from nexus.agent.tools import build_tools

    return [spec.schema() for spec in build_tools(SkillLibrary.load().body).values()]


# --- spoken turns (ADR 0002 decision 6): the flag reaches the prompt ------------------------


async def test_only_a_spoken_turn_has_the_spoken_style_in_its_prompt(uow: UowFactory) -> None:
    from langchain_core.messages import SystemMessage

    from nexus.agent.graph import SPOKEN_STYLE

    user = await person(uow)
    model = scripted(say("About fourteen hundred left."), say("Here."))
    service = build(uow, model)
    await service.handle_text(user.id, "how's this month", "web:1:1", spoken=True)
    await service.handle_text(user.id, "and now typed", "web:1:2")
    spoken, typed = (
        next(str(m.content) for m in seen if isinstance(m, SystemMessage)) for seen in model.seen
    )
    assert SPOKEN_STYLE in spoken
    assert SPOKEN_STYLE not in typed  # the flag is the run's, not the thread's
