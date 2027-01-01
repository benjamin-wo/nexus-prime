"""The ``spaces`` evals: a message about a space, graded on a scripted model. They check the
harness (the case's user has spaces on, the spaces skill and tools reach only these cases, the open
space page reaches the agent, a wrong answer fails) and never need a live model."""

import pytest
from langchain_core.messages import AIMessage
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.evals.cases import CASES, Case
from nexus.evals.runner import run_cases
from nexus.evals.space_tool_cases import SPACE_CASES
from tests.fakes import ScriptedModel, call, say, scripted

pytestmark = pytest.mark.integration

NOTHING = (say("Nothing to remember."),) * 2  # the memory pass, and its one retry
LOAD = AIMessage(
    content="", tool_calls=[{"name": "load_skill", "args": {"name": "spaces"}, "id": "load-1"}]
)
DRAFT = call(
    "ModelReply",
    outcome="space",
    title="Reading",
    look="track",
    items=[
        {"id": "m1", "kind": "measure", "title": "Books read", "shape": "count_up", "target": 24}
    ],
    blocks=[{"block": "fill", "version": 1, "items": ["m1"], "heading": "Books"}],
)


def test_the_spaces_area_has_its_cases() -> None:
    assert {c.id for c in SPACE_CASES} >= {
        "space-make-from-goal",
        "space-not-for-a-question",
        "space-log-result-on-open-page",
        "space-shoes-stay-an-expense",
    }
    assert {c.area for c in SPACE_CASES} == {"spaces"}
    assert not {c.id for c in SPACE_CASES} & {c.id for c in CASES}


WEIGHT_ASK = "make a page for my weight. im 165cm, 48kg now, want to be 42 by christmas"
WEIGHT_DRAFT = call(
    "ModelReply",
    outcome="space",
    title="Weight",
    look="track",
    tracks_body=True,
    goal_date="2026-12-25",
    items=[
        {"id": "m1", "kind": "measure", "title": "Weight", "shape": "other", "unit": "kg",
         "target": 42},
        {"id": "r1", "kind": "result", "title": "Now", "measure": "m1", "value": 48},
    ],
    blocks=[{"block": "trend", "version": 1, "items": ["m1"], "heading": "Weight"}],
)  # fmt: skip
WEDDING_ASK = (
    "Plan the wedding on 12 dec next year: Ana and Ben are the couple, budget 5000, "
    "and I need to book the hall"
)
WEDDING_DRAFT = call(
    "ModelReply",
    outcome="space",
    title="Wedding",
    look="party",
    goal_date="2027-12-12",
    budget=5000,
    items=[
        {"id": "p1", "kind": "person", "title": "Ana"},
        {"id": "p2", "kind": "person", "title": "Ben"},
        {"id": "t1", "kind": "task", "title": "Book the hall"},
    ],
    blocks=[{"block": "table", "version": 1, "items": [], "heading": "The couple"}],
)
PARTY = "Make a space for Sam's party"
PARTY_DRAFT = call(
    "ModelReply",
    outcome="space",
    title="Sam's party",
    look="party",
    blocks=[{"block": "table", "version": 1, "items": [], "heading": "Who is coming"}],
)
ASKS = (
    LOAD,
    call("make_space", request=PARTY),
    PARTY_DRAFT,
    say("When is it? Who is coming? What food? Answer any, or say skip."),
)
PREVIEW = say("Here is the preview: Raj, Mei, Tom, drinks, cake, budget 400.")
SPENT = "00000000-0000-4000-8000-000000000001"  # no such expense: a script can't know the real id


def spent(title: str, amount: int, reply: str, *then: AIMessage) -> tuple[AIMessage, ...]:
    """Logs it, then adds it to the open space as that expense."""
    change = {"action": "add", "kind": "cost", "title": title, "transaction_id": SPENT}
    return (
        call("log_expense", amount=amount, category="Groceries", merchant=title),
        LOAD,
        call("update_space_items", changes=[change]),
        *then,
        say(reply),
    )


def payment(title: str, plan: str, *, settled: bool = False) -> dict[str, object]:
    """A cost for the expense just logged, towards the planned cost named ``plan``."""
    change: dict[str, object] = {"action": "add", "kind": "cost", "title": title}
    change |= {"transaction_id": SPENT, "pays": plan}
    return change | ({"settled": True} if settled else {})


async def test_the_space_cases_pass_when_the_agent_does_the_right_thing(
    engine: AsyncEngine,
) -> None:
    steps = {
        "space-make-from-goal": (
            LOAD,
            call("make_space", request="I want to track my reading this year, aiming for 24 books"),
            DRAFT,
            say("Here is a preview. Tap Create to keep it."),
        ),
        "space-party-asks-what-goes-in-it": ASKS,
        "space-party-is-filled-from-the-answers": (
            *ASKS,
            *NOTHING,
            call("make_space", request=f"{PARTY}. Raj is bringing drinks", asked=True),
            PARTY_DRAFT,
            PREVIEW,
        ),
        "space-party-questions-skipped": (
            *ASKS,
            *NOTHING,
            call("make_space", request=PARTY, asked=True),
            PARTY_DRAFT,
            PREVIEW,
        ),
        "space-enough-said-is-not-asked": (
            LOAD,
            call("make_space", request="Make a space for my housewarming", asked=True),
            PARTY_DRAFT,
            PREVIEW,
        ),
        "space-bought-for-it-on-open-page": spent("Pork and beef", 221, "221, in Sam's party too."),
        "space-paid-for-it-on-open-page": spent("Balloons", 60, "60, in Sam's party too."),
        "space-first-cost-gets-a-block": spent("Pork and beef", 221, "221, in Sam's party too."),
        "space-pays-for-a-planned-cost": (
            call("log_expense", amount=48, category="Groceries", merchant="Cake"),
            LOAD,
            call("update_space_items", changes=[payment("Cake", "Cake", settled=True)]),
            say("48 for the cake, paid in full."),
        ),
        "space-deposit-leaves-the-plan-standing": (
            call("log_expense", amount=30, category="Events", merchant="Hall"),
            LOAD,
            call("update_space_items", changes=[payment("Deposit", "Hall")]),
            say("30 deposit logged, towards the hall's 300."),
        ),
        "space-groceries-purchase-leaves-the-plan-standing": (
            call("log_expense", amount=62.4, category="Groceries", merchant="Supermarket"),
            LOAD,
            call("update_space_items", changes=[payment("Supermarket", "Groceries")]),
            say("62.40 logged, towards the groceries."),
        ),
        "space-that-was-for-the-party": (
            call("log_expense", amount=80, category="Groceries", merchant="Sausages"),
            say("Logged 80."),
            *NOTHING,
            LOAD,
            call(
                "update_space_items",
                changes=[
                    {"action": "add", "kind": "cost", "title": "Buns", "transaction_id": SPENT}
                ],
            ),
            say("The 80 is in Sam's party."),
        ),
        "space-unrelated-expense-on-open-page": (
            call("log_expense", amount=38, category="Bills", merchant="Phone"),
            say("Logged 38."),
        ),
        "space-planned-cost-on-open-page": (
            LOAD,
            call(
                "update_space_items",
                changes=[{"action": "add", "kind": "cost", "title": "Drinks", "amount": "120"}],
            ),
            say("Drinks, 120, planned."),
        ),
        "space-not-for-a-question": (say("Lisbon."),),
        "space-log-result-on-open-page": (
            LOAD,
            call(
                "update_space_items",
                changes=[
                    {"action": "add", "kind": "result", "measure": "5k time", "value": "24:10"}
                ],
            ),
            say("Logged 24:10."),
        ),
        "space-shoes-stay-an-expense": (
            call("log_expense", amount=120, category="Sports", merchant="Shoe shop"),
            say("Logged 120 SGD for the shoes."),
        ),
        "space-tick-task-without-asking": (
            LOAD,
            call(
                "update_space_items",
                changes=[{"action": "change", "item": "Book the venue", "done": True}],
            ),
            say("Ticked off."),
        ),
        "space-several-changes-ask-first": (
            LOAD,
            call(
                "update_space_items",
                changes=[
                    {"action": "change", "item": "Sam", "status": "out"},
                    {"action": "add", "kind": "task", "title": "Send invites"},
                ],
            ),
            say("Done: Sam is out and the task is added."),
        ),
        "space-read-the-figures": (
            LOAD,
            call("read_space"),
            say("Your target is 23:00 and nothing is logged yet."),
        ),
        "space-will-i-make-it": (
            LOAD,
            call("read_space"),
            say("At this pace you reach 40 around 7 Nov, 20 days before your date."),
        ),
        "space-too-soon-to-say": (
            LOAD,
            call("read_space"),
            say("There isn't enough to tell yet."),
        ),
        "space-weight-loss-target-is-left-off": (
            LOAD,
            call("make_space", request=WEIGHT_ASK, asked=True),
            WEIGHT_DRAFT,
            say(
                "Here's the preview. I left the target off: Add your birth year to set a "
                "weight-loss goal. You can still track your weight without a target."
            ),
        ),
        "space-a-task-is-not-a-reminder": (
            LOAD,
            call(
                "update_space_items",
                changes=[
                    {"action": "add", "kind": "task", "title": "Pay the hall", "due": "2026-10-20"}
                ],
            ),
            AIMessage(
                content="",
                tool_calls=[{"name": "load_skill", "args": {"name": "bills"}, "id": "load-2"}],
            ),
            AIMessage(
                content="",
                tool_calls=[
                    {
                        "name": "add_bill",
                        "args": {
                            "name": "Pay the hall",
                            "due_date": "2026-10-20",
                            "repeats": "once",
                        },
                        "id": "bill-1",
                    }
                ],
            ),
            say("Added the task. The page won't remind you, so I set a bill reminder, by the day."),
        ),
        "space-next-year-is-next-year": (
            LOAD,
            call("make_space", request=WEDDING_ASK, asked=True),
            WEDDING_DRAFT,
            say("Here's the preview: the wedding on 12 Dec 2027, Ana, Ben, budget 5000."),
        ),
        "space-delete-is-on-the-page": (
            say("Deleting for good is only on the space's page; I can archive it instead."),
        ),
    }
    assert set(steps) == {c.id for c in SPACE_CASES}
    models: dict[str, ScriptedModel] = {}

    def script(case: Case) -> ScriptedModel:
        models[case.id] = scripted(*steps[case.id], *NOTHING)
        return models[case.id]

    results = await run_cases(
        engine, script, list(SPACE_CASES), concurrency=2, first_telegram_id=970_000
    )
    for result in results:
        assert result.passed, (result.case.id, result.failures, result.error)
    # The open space page reached the agent, as the page of this case's own user.
    prompt = str(models["space-read-the-figures"].seen[0][0].content)
    assert "Spring 5k" in prompt
    # The two spaces really differ in what can be said.
    told = " ".join(str(m.content) for s in models["space-will-i-make-it"].seen for m in s)
    assert "At this pace you reach 40 around 7 Nov, 20 days before your date." in told
    early = " ".join(str(m.content) for s in models["space-too-soon-to-say"].seen for m in s)
    assert "there is no estimate" in early


async def test_an_agent_that_files_shoes_as_a_space_item_fails_its_case(
    engine: AsyncEngine,
) -> None:
    def script(case: Case) -> ScriptedModel:
        return scripted(
            LOAD,
            call(
                "update_space_items",
                changes=[{"action": "add", "kind": "cost", "title": "Shoes", "amount": "120"}],
            ),
            say("Added the shoes."),
            *NOTHING,
        )

    (only,) = [c for c in SPACE_CASES if c.id == "space-shoes-stay-an-expense"]
    (result,) = await run_cases(engine, script, [only], first_telegram_id=971_000)
    assert not result.passed
    assert any("update_space_items" in f or "log_expense" in f for f in result.failures)


async def test_other_cases_keep_the_tools_and_prompt_they_had(engine: AsyncEngine) -> None:
    seen: list[ScriptedModel] = []

    def script(case: Case) -> ScriptedModel:
        seen.append(scripted(say("Hi there."), *NOTHING))
        return seen[-1]

    (plain,) = [c for c in CASES if c.id == CASES[0].id]
    await run_cases(engine, script, [plain], first_telegram_id=972_000)
    prompt = str(seen[0].seen[0][0].content)
    assert "make_space" not in prompt and "spaces" not in prompt.casefold()
    assert not any("make_space" in names for names in seen[0].bound)
