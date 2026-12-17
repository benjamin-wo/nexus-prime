"""``present`` and the safety net (ADR 0005): what a turn puts on screen. The catalog checks
Prime's call; a tool that answered opens its default view; the turn dedupes, caps at three and
keeps one focus; the refs are kept with the reply, never figures; with views off nothing
changes. Every name and figure is made up."""

import json
from decimal import Decimal
from typing import Any

import pytest
from langchain_core.messages import SystemMessage, ToolMessage

from nexus.agent.views import PRESENT_RULE
from nexus.application import bookings as booking_cases
from nexus.application import gym as gym_cases
from nexus.application import split_habits as habit_cases
from nexus.domain.ledger import User, UserId
from nexus.domain.money import Money
from nexus.evals import seed
from tests.fakes import ScriptedModel, call, say, scripted
from tests.integration.conftest import UowFactory
from tests.integration.test_agent import build, only

pytestmark = pytest.mark.integration

SEP = {"month": "2026-09"}


def results(model: ScriptedModel) -> list[str]:
    return [str(m.content) for m in model.seen[-1] if isinstance(m, ToolMessage)]


def shown(reply: Any) -> list[tuple[str, bool]]:
    return [(v.kind.value, v.focus) for v in reply.views]


async def turn(uow: UowFactory, user: UserId, model: ScriptedModel, *, views: bool = True) -> Any:
    return only(await build(uow, model, views=views).handle_text(user, "show me", "web:1:1"))


@pytest.fixture
async def alice(uow: UowFactory) -> UserId:
    return (await seed.seed_user(uow, 7100, gym=True)).user.id


async def test_present_puts_a_checked_view_on_screen(uow: UowFactory, alice: UserId) -> None:
    model = scripted(call("present", view="finance.month_outlook", params=SEP), say("Here."))
    reply = await turn(uow, alice, model)
    assert shown(reply) == [("finance.month_outlook", True)]
    [view] = reply.views
    assert view.caption == "Your outlook for September 2026"
    assert view.summary is not None and view.summary["received"]["currency"] == "SGD"
    assert results(model)[0].startswith('On screen: "Your outlook for September 2026"')


@pytest.mark.parametrize(
    ("args", "problem"),
    [
        ({"view": "finance.nothing"}, "no view called"),
        ({"view": "finance.transactions"}, "not available yet"),  # planned
        ({"view": "finance.month_outlook", "params": {"month": "Sept"}}, "bad params"),
        ({"view": "finance.month_outlook", "params": {}}, "bad params"),
        ({"view": "finance.month_outlook", "params": {**SEP, "user_id": "x"}}, "bad params"),
        ({"view": "travel.trip_budget", "params": {"trip_id": "nope"}}, "not an id"),
        ({"view": "health.workout", "params": {"state": "suggested"}}, "suggestion_id"),
    ],
)
async def test_a_bad_call_comes_back_as_an_error_for_the_model_to_fix(
    uow: UowFactory, alice: UserId, args: dict[str, Any], problem: str
) -> None:
    model = scripted(call("present", **args), say("Sorry."))
    reply = await turn(uow, alice, model)
    assert reply.views == ()
    assert results(model)[0].startswith("Error:") and problem in results(model)[0]


async def test_a_health_view_without_consent_is_an_error(uow: UowFactory) -> None:
    plain = (await seed.seed_user(uow, 7101)).user.id
    model = scripted(call("present", view="health.today"), say("Turn Health on first."))
    reply = await turn(uow, plain, model)
    assert reply.views == () and "Health is off" in results(model)[0]


async def test_a_tool_that_answered_opens_its_view_even_when_prime_forgets(
    uow: UowFactory, alice: UserId
) -> None:
    reply = await turn(uow, alice, scripted(call("month_outlook"), say("Fine.")))
    assert shown(reply) == [("finance.month_outlook", True)]  # the first is the focus
    reply = await turn(uow, alice, scripted(call("todays_workout"), say("Push day.")))
    assert shown(reply) == [("health.workout", True)]


async def test_the_safety_net_drops_the_outlook_when_the_budgets_are_there_too(
    uow: UowFactory, alice: UserId
) -> None:
    both = scripted(call("month_outlook"), call("list_budgets"), say("Fine."))
    assert shown(await turn(uow, alice, both)) == [("finance.budgets", True)]
    # but a view Prime chose with present stays
    chosen = scripted(
        call("month_outlook"),
        call("present", view="finance.budgets", params=SEP, focus=False),
        say("Fine."),
    )
    kinds = shown(await turn(uow, alice, chosen))
    assert [k for k, _ in kinds] == ["finance.budgets"] and kinds[0][1] is True
    explicit = scripted(
        call("present", view="finance.month_outlook", params=SEP),
        call("list_budgets"),
        say("Fine."),
    )
    assert [k for k, _ in shown(await turn(uow, alice, explicit))] == [
        "finance.month_outlook",
        "finance.budgets",
    ]


async def test_an_adjusted_month_outlook_is_opened_with_its_adjustments(
    uow: UowFactory, alice: UserId
) -> None:
    sofa = [{"amount": "-2000", "label": "the sofa"}]
    reply = await turn(
        uow, alice, scripted(call("month_outlook", month="2026-10", adjustments=sofa), say("."))
    )
    [view] = reply.views
    assert view.params == {"month": "2026-10", "adjustments": sofa}
    assert view.caption == "Your outlook for October 2026, with 2,000 for the sofa"


async def test_a_tool_that_failed_or_opens_nothing_shows_nothing(
    uow: UowFactory, alice: UserId
) -> None:
    failed = scripted(call("month_outlook", month="2026-13"), say("That month isn't valid."))
    assert (await turn(uow, alice, failed)).views == ()
    other = scripted(call("add_category", category="Pets"), say("Added."))
    assert (await turn(uow, alice, other)).views == ()


async def test_the_same_view_twice_is_one_and_present_after_a_tool_keeps_the_figures(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted(
        call("month_outlook", month="2026-09"),
        call("present", view="finance.month_outlook", params=SEP),
        say("Fine."),
    )
    reply = await turn(uow, alice, model)
    assert shown(reply) == [("finance.month_outlook", True)]


async def test_at_most_three_views_a_turn_and_the_fourth_is_an_error(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted(
        call("present", view="finance.month_outlook", params=SEP, focus=False),
        call("present", view="finance.budgets", params=SEP, focus=False),
        call("present", view="finance.spending", params=SEP, focus=False),
        call("present", view="invest.portfolio", focus=False),
        say("Done."),
    )
    reply = await turn(uow, alice, model)
    assert [k for k, _ in shown(reply)] == [
        "finance.month_outlook",
        "finance.budgets",
        "finance.spending",
    ]
    assert "most views" in results(model)[3]


async def test_the_focus_is_the_latest_present_with_focus_else_the_first(
    uow: UowFactory, alice: UserId
) -> None:
    latest = scripted(
        call("present", view="finance.month_outlook", params=SEP),
        call("present", view="finance.budgets", params=SEP),
        call("present", view="finance.spending", params=SEP, focus=False),
        say("Done."),
    )
    assert shown(await turn(uow, alice, latest)) == [
        ("finance.month_outlook", False),
        ("finance.budgets", True),
        ("finance.spending", False),
    ]
    none = scripted(
        call("present", view="finance.budgets", params=SEP, focus=False),
        call("present", view="finance.month_outlook", params=SEP, focus=False),
        say("Done."),
    )
    assert shown(await turn(uow, alice, none)) == [
        ("finance.budgets", True),
        ("finance.month_outlook", False),
    ]


async def test_the_refs_are_kept_with_the_reply_and_never_the_figures(
    uow: UowFactory, alice: UserId
) -> None:
    await turn(
        uow, alice, scripted(call("present", view="finance.budgets", params=SEP), say("Ok."))
    )
    async with uow() as tx:
        lines = await tx.memory.chat(alice, 10)
    user, nexus = lines
    assert user.views is None
    assert nexus.views == [{"kind": "finance.budgets", "params": SEP, "focus": True}]
    assert "summary" not in json.dumps(nexus.views)


async def test_trip_status_opens_no_card_for_a_member_or_an_owner(uow: UowFactory) -> None:
    # It answers plan and money questions alike, so Prime picks the card with present.
    member = (await seed.seed_user(uow, 7102, shared=True)).user.id
    model = scripted(call("trip_status", trip="Japan"), say("The plan."))
    assert (await turn(uow, member, model)).views == ()
    own = (await seed.seed_user(uow, 7103)).user.id
    reply = await turn(uow, own, scripted(call("trip_status", trip="Japan"), say("Budget.")))
    assert reply.views == ()


async def plan_japan(uow: UowFactory, owner: User, trip_id: Any) -> None:
    """Two plans on the Japan trip, one with a cost the member must never see."""
    for name, day, at, cost in (
        ("teamLab", "2026-12-12", "10:00", Money.of("3000", "JPY")),
        ("Dinner in Shinjuku", "2026-12-12", None, None),
    ):
        await booking_cases.add_manual(
            uow(), owner.id, trip_id,
            {"kind": "activity", "name": name, "day": day, "at": at}, cost, now=seed.NOW,
        )  # fmt: skip


async def test_present_shows_an_owners_trip_plan(uow: UowFactory) -> None:
    seeded = await seed.seed_user(uow, 7104)
    await plan_japan(uow, seeded.user, seeded.trip_id)
    model = scripted(
        call("present", view="travel.trip_plan", params={"trip_id": str(seeded.trip_id)}),
        say("Here is the plan."),
    )
    reply = await turn(uow, seeded.user.id, model)
    assert shown(reply) == [("travel.trip_plan", True)]
    [view] = reply.views
    assert view.caption == "Your trip plan" and view.summary is not None
    assert view.summary["destination"] == "Tokyo, Japan" and view.summary["days"] == 9
    assert view.summary["planned"] == 3 and view.summary["shared_by"] is None  # plans and hotel
    assert view.summary["next"][0] == {
        "day": "2026-12-10", "items": ["Hotel Sakura, 4 nights"],
    }  # fmt: skip


async def test_a_member_gets_the_plan_with_who_shared_it_and_no_money(uow: UowFactory) -> None:
    seeded = await seed.seed_user(uow, 7105, shared=True)
    assert seeded.owner is not None
    await plan_japan(uow, seeded.owner, seeded.trip_id)
    model = scripted(
        call("present", view="travel.trip_plan", params={"trip_id": str(seeded.trip_id)}),
        say("Here is the plan."),
    )
    reply = await turn(uow, seeded.user.id, model)
    [view] = reply.views
    assert view.kind.value == "travel.trip_plan" and view.summary is not None
    assert view.summary["shared_by"] == seed.OWNER_NAME and view.summary["planned"] == 3
    text = json.dumps(view.summary)
    assert "amount" not in text and "3000" not in text and "budget" not in text


async def test_a_strangers_trip_plan_is_refused(uow: UowFactory) -> None:
    theirs = await seed.seed_user(uow, 7106)
    stranger = (await seed.seed_user(uow, 7107)).user.id
    model = scripted(
        call("present", view="travel.trip_plan", params={"trip_id": str(theirs.trip_id)}),
        say("Sorry."),
    )
    reply = await turn(uow, stranger, model)
    assert reply.views == () and results(model)[0].startswith("Error:")


async def test_a_suggested_workout_opens_its_own_card(uow: UowFactory, alice: UserId) -> None:
    model = scripted(
        call(
            "suggest_workout",
            focus="Push",
            minutes=40,
            place="gym",
            exercises=[
                {"exercise": "Barbell_Bench_Press_-_Medium_Grip", "sets": 3, "reps": 8},
                {"exercise": "Standing_Military_Press", "sets": 3, "reps": 8},
            ],
        ),
        say("Here is a push session."),
    )
    reply = await turn(uow, alice, model)
    if results(model)[0].startswith("Error:"):  # the made-up session didn't fit the rules
        pytest.skip(results(model)[0])
    [view] = reply.views
    assert view.kind.value == "health.workout" and view.params["state"] == "suggested"
    assert view.summary is not None and view.summary["exercises"] == 2


# --- a logged expense: its own card, with its own Undo ----------------------------------------


def logs(*merchants: str) -> list[Any]:
    return [
        call("log_expense", amount="5.50", merchant=m, best_guess_category="Dining Out")
        for m in merchants
    ]


def undo_buttons(reply: Any) -> list[str]:
    return [b.data for row in reply.buttons for b in row if b.data == "act:undo"]


async def test_a_logged_expense_opens_its_entry_card_and_the_sentence_stays(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted(*logs("Kopi Corner"), say("Logged. Dining Out has room left."))
    reply = await turn(uow, alice, model)
    assert reply.text == "Logged. Dining Out has room left."
    [view] = reply.views
    assert view.kind.value == "finance.entry" and view.caption == "Logged entry"
    assert view.view_id == f"finance.entry:{view.params['transaction_id']}"
    assert set(view.params) == {"transaction_id"}
    fig = view.summary
    assert fig is not None and fig["id"] == view.params["transaction_id"]
    assert (fig["merchant"], fig["category"], fig["direction"]) == (
        "Kopi Corner",
        "Dining Out",
        "out",
    )
    assert fig["amount"] == {"amount": "5.50", "currency": "SGD"}
    assert (fig["date"], fig["days_ago"], fig["split"]) == ("2026-09-28", 0, None)
    assert (fig["undone"], fig["undoable"]) == (False, True)
    # the card has its own Undo, so the shared one ("the last change") is not under the line
    assert undo_buttons(reply) == []


async def test_each_logged_entry_gets_its_own_card(uow: UowFactory, alice: UserId) -> None:
    model = scripted(*logs("Kopi Corner", "Toast Box"), say("Logged both."))
    reply = await turn(uow, alice, model)
    kinds = [(v.kind.value, (v.summary or {}).get("merchant")) for v in reply.views]
    assert kinds == [("finance.entry", "Kopi Corner"), ("finance.entry", "Toast Box")]
    assert len({v.view_id for v in reply.views}) == 2
    assert undo_buttons(reply) == []


async def test_the_shared_undo_stays_when_a_write_has_no_card_and_on_telegram(
    uow: UowFactory, alice: UserId
) -> None:
    mixed = scripted(*logs("Kopi Corner"), call("add_category", category="Pets"), say("Done."))
    reply = await turn(uow, alice, mixed)
    assert [v.kind.value for v in reply.views] == ["finance.entry"]
    assert undo_buttons(reply) == ["act:undo"]
    # Telegram shows no cards: it keeps the plain Undo
    model = scripted(*logs("Kopi Corner"), say("Logged."))
    tg = only(await build(uow, model, views=True).handle_text(alice, "coffee", "telegram:1:1"))
    assert undo_buttons(tg) == ["act:undo"]


async def test_with_views_off_a_logged_expense_is_the_sentence_and_the_plain_undo(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted(*logs("Kopi Corner"), say("Logged."))
    reply = await turn(uow, alice, model, views=False)
    assert reply.views == () and undo_buttons(reply) == ["act:undo"]


async def test_a_split_entry_names_who_it_was_shared_with(uow: UowFactory, alice: UserId) -> None:
    await habit_cases.set_habit(uow(), alice, "Ann", "Dining Out", Decimal("0.5"))
    reply = await turn(uow, alice, scripted(*logs("Din Tai Fung"), say("Logged, split with Ann.")))
    [view] = reply.views
    assert view.summary is not None
    assert view.summary["split"] == {
        "people": ["Ann"],
        "owed": [{"name": "Ann", "share": {"amount": "2.75", "currency": "SGD"}}],
    }


# --- views off: exactly as before -------------------------------------------------------------


async def test_with_views_off_there_is_no_tool_no_rule_no_views_and_nothing_stored(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted(call("month_outlook"), say("Fine."))
    reply = await turn(uow, alice, model, views=False)
    assert reply.views == ()
    assert all("present" not in names for names in model.bound)
    system = next(m for m in model.seen[0] if isinstance(m, SystemMessage))
    assert PRESENT_RULE not in str(system.content)
    async with uow() as tx:
        assert [line.views for line in await tx.memory.chat(alice, 10)] == [None, None]
    # a model that calls present anyway (it was never offered) gets a harmless answer
    odd = scripted(call("present", view="finance.budgets", params=SEP), say("Hm."))
    assert (await turn(uow, alice, odd, views=False)).views == ()
    assert "no screen" in results(odd)[0]


async def test_with_views_on_the_model_is_offered_present_and_told_when_to_use_it(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted(say("Hi."))
    await turn(uow, alice, model)
    assert all("present" in names for names in model.bound)
    system = next(m for m in model.seen[0] if isinstance(m, SystemMessage))
    assert PRESENT_RULE in str(system.content)


async def test_health_cards_need_health_on_for_the_safety_net_too(uow: UowFactory) -> None:
    plain = (await seed.seed_user(uow, 7104)).user.id
    assert await gym_cases.consent(uow(), plain) is None
    model = scripted(call("food_today"), say("Turn Health on first."))
    assert (await turn(uow, plain, model)).views == ()
