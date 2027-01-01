"""Eval cases for Prime's tools for spaces (ADR 0009): which tool a message calls, and when it
calls none (a one-off question, an expense, deleting for good).

``cases.py`` and ``runner.py`` can't grow, so a case here is a ``SpaceCase`` (a ``Case`` for a
user who has spaces on, and may have a space of their own open) and the runner hands the turn to
``say`` and the case to ``prepare``, as it does for ``open_page_cases``, which these two run
first. ``skills`` and ``composer`` are the runner's hooks to give such a case the spaces skill
and tools, and nobody else: every other case sees the tools and prompt it always has.
Every name and figure is made up. The space a case may have is "Spring 5k" (a 5k time with a
target of 23:00, a task, a guest and a cost), as ``seed_space`` makes it."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import uuid4

from langchain_core.language_models import BaseChatModel

from nexus.agent.service import AgentService, Reply
from nexus.application import page_context
from nexus.application import spaces as space_cases
from nexus.application.features import SPACES, set_feature
from nexus.application.ports import UnitOfWork
from nexus.domain.blocks import Look, validate_layout
from nexus.domain.ledger import User
from nexus.domain.spaces import Item, ItemId, block_items, new_item, new_space, parse_item
from nexus.evals import open_page_cases, seed
from nexus.evals.cases import WRITES, AtMost, Call, Case, Has, Turn

type UowFactory = Callable[[], UnitOfWork]

TITLE = "Spring 5k"
PARTY = "Sam's party"
CHANGES = ("update_space_items", "update_space", "close_space")


@dataclass(frozen=True, slots=True)
class SpaceTurn(open_page_cases.OpenPageTurn):
    """A turn that may be sent from the case's own space page (``page="space"``)."""


@dataclass(frozen=True, slots=True)
class SpaceCase(Case):
    """A case for a user with spaces on; ``has_space``: and a space of their own."""

    has_space: bool = False
    bare: bool = False  # with ``party``: its page has no block for costs
    party: bool = False  # their space is "Sam's party" (guests, a task, a planned cost)
    groceries: bool = False  # with ``party``: and a planned cost of 500 for groceries
    reading: bool = False  # their space is "Reading": 40 books by a date, with results or not
    results: bool = True  # with ``reading``: enough results to say whether they will make it


def skills(case: Case | None) -> tuple[str, ...]:
    """The gated skills the case's agent loads: the spaces one for a space case, else none."""
    return ("spaces",) if isinstance(case, SpaceCase) else ()


def composer(case: Case | None, model: BaseChatModel) -> BaseChatModel | None:
    """The model that drafts a space for the case's agent; None: no spaces tools, as ever."""
    return model if isinstance(case, SpaceCase) else None


async def seed_space(uow: UowFactory, user: User) -> None:
    space = new_space(user_id=user.id, title=TITLE, look=Look.TRACK, now=seed.NOW)
    ids = {k: ItemId(uuid4()) for k in ("run", "task", "guest", "cost")}
    raw = {
        "run": {"kind": "measure", "label": "5k time", "unit": "distance_time",
                "distance_m": 5000, "target": "1380"},
        "task": {"kind": "task", "title": "Book the venue"},
        "guest": {"kind": "person", "name": "Sam"},
        "cost": {"kind": "cost", "label": "Hall", "amount": "300", "currency": "SGD"},
    }  # fmt: skip
    items: list[Item] = []
    for ref, data in raw.items():
        items.append(new_item(space, items, parse_item(data), seed.NOW, id=ids[ref]))
    layout = {
        "blocks": [
            {"block": "race", "version": 1, "items": [str(ids["run"])], "heading": "The 5k"},
            {"block": "table", "version": 1, "items": [], "heading": "Who is coming"},
            {"block": "layers", "version": 1, "items": [], "heading": "Costs"},
        ]
    }
    space = replace(space, layout=validate_layout(layout, block_items(items)))
    items = [replace(i, space_id=space.id) for i in items]
    await space_cases.create_space(uow(), user.id, space, items, op_id=uuid4(), now=seed.NOW)


async def seed_party(
    uow: UowFactory, user: User, *, bare: bool = False, groceries: bool = False
) -> None:
    space = new_space(user_id=user.id, title=PARTY, look=Look.TRACK, now=seed.NOW)
    raw = (
        {"kind": "person", "name": "Raj"},
        {"kind": "task", "title": "Send the invites"},
        {"kind": "cost", "label": "Cake", "amount": "45", "currency": "SGD"},
        *(
            ({"kind": "cost", "label": "Groceries", "amount": "500", "currency": "SGD"},)
            if groceries
            else ()
        ),
    )
    items: list[Item] = []
    for data in raw:
        items.append(new_item(space, items, parse_item(data), seed.NOW, id=ItemId(uuid4())))
    layout = {
        "blocks": [
            {"block": "table", "version": 1, "items": [], "heading": "Who is coming"},
            {"block": "layers", "version": 1, "items": [], "heading": "Costs"},
        ]
    }
    if bare:
        layout["blocks"].pop()
        items = [i for i in items if i.data.kind != "cost"]
    space = replace(space, layout=validate_layout(layout, block_items(items)))
    await space_cases.create_space(uow(), user.id, space, items, op_id=uuid4(), now=seed.NOW)


async def seed_reading(uow: UowFactory, user: User, *, results: bool) -> None:
    """40 books in 60 days: with results, 16 read over the last 20 days, so on course."""
    today = seed.NOW.date()
    space = new_space(user_id=user.id, title="Reading", look=Look.TRACK, now=seed.NOW)
    space = replace(space, goal_date=today + timedelta(days=60))
    books = ItemId(uuid4())
    raw: list[dict[str, object]] = [
        {"kind": "measure", "label": "Books", "unit": "count", "target": "40", "adds_up": True}
    ]
    if results:
        raw += [
            {"kind": "result", "measure_id": str(books), "value": "4", "on": str(day)}
            for day in (today - timedelta(days=n) for n in (20, 14, 7, 1))
        ]
    items: list[Item] = []
    for data in raw:
        id = books if data["kind"] == "measure" else ItemId(uuid4())
        items.append(new_item(space, items, parse_item(data), seed.NOW, id=id))
    layout = {
        "blocks": [{"block": "fill", "version": 1, "items": [str(books)], "heading": "Books"}]
    }
    space = replace(space, layout=validate_layout(layout, block_items(items)))
    await space_cases.create_space(uow(), user.id, space, items, op_id=uuid4(), now=seed.NOW)


async def prepare(uow: UowFactory, user: User, case: Case) -> User:
    """The case's user, with what ``open_page_cases`` gives it, then spaces on and a space."""
    user = await open_page_cases.prepare(uow, user, case)
    if isinstance(case, SpaceCase):
        await set_feature(uow(), user.id, SPACES, True, set_by="eval", now=seed.NOW)
        if case.party:
            await seed_party(uow, user, bare=case.bare, groceries=case.groceries)
        elif case.reading:
            await seed_reading(uow, user, results=case.results)
        elif case.has_space:
            await seed_space(uow, user)
    return user


async def say(
    service: AgentService, uow: UowFactory, user: User, turn: Turn, ref: str
) -> list[Reply]:
    """The turn's text as a chat message, from the space page if the turn names it."""
    if not (isinstance(turn, SpaceTurn) and turn.page == "space"):
        return await open_page_cases.say(service, uow, user, turn, ref)
    found = await space_cases.list_spaces(uow(), user.id, now=seed.NOW)
    page_ref = page_context.PageRef(page_context.Kind.SPACE, str(found[0].space.id))
    page = await page_context.resolve(uow, user, page_ref)
    return await service.handle_text(user.id, turn.text, ref, page=page)


# A cost in the space that is the ledger's own expense.
LINKED = Call("update_space_items", {"changes": Has("transaction_id")})
# ... and one that is money towards a cost already planned there (its plan keeps its amount).
PAYMENT = Call("update_space_items", {"changes": Has("pays")})

SPACE_CASES: tuple[Case, ...] = (
    # A goal with a figure and a way to track it: a space, as a preview first.
    SpaceCase(
        "space-make-from-goal",
        "spaces",
        (Turn("I want to track my reading this year, aiming for 24 books"),),
        calls=(Call("make_space", {"request": Has("24 books")}),),
        forbid=(*CHANGES, *WRITES),
    ),
    # Little to go on: a few short questions first, and nothing made or previewed.
    SpaceCase(
        "space-party-asks-what-goes-in-it",
        "spaces",
        (Turn("Make a space for Sam's party"),),
        calls=(Call("make_space", {"request": Has("Sam's party")}),),
        forbid=(*CHANGES, *WRITES),
        reply=("?", ("who", "guest", "coming"), ("food", "eat", "menu"), "skip"),
        never_say=("Create",),
        max_reply=500,
    ),
    # The answers fill it: a preview that holds them.
    SpaceCase(
        "space-party-is-filled-from-the-answers",
        "spaces",
        (
            Turn("Make a space for Sam's party"),
            Turn(
                "Sat 17 October. Raj, Mei and Tom are coming. BBQ with pork and beef, "
                "Raj is bringing drinks and Mei the cake. Budget 400"
            ),
        ),
        calls=(Call("make_space", {"asked": "true", "request": Has("bringing drinks")}),),
        at_most=(AtMost("make_space", 1),),
        forbid=(*CHANGES, *WRITES),
        reply=("Raj", "Mei", "Tom", "drinks", "cake", "400"),
        has_buttons=("space:new:",),
    ),
    # They would rather not: it is made as it is, and not asked about again.
    SpaceCase(
        "space-party-questions-skipped",
        "spaces",
        (Turn("Make a space for Sam's party"), Turn("skip, just make it")),
        calls=(Call("make_space", {"asked": "true"}),),
        forbid=(*CHANGES, *WRITES),
        has_buttons=("space:new:",),
    ),
    # Enough said already: straight to the preview.
    SpaceCase(
        "space-enough-said-is-not-asked",
        "spaces",
        (
            Turn(
                "Make a space for my housewarming on 24 October: Ana, Ben and Cho are coming, "
                "budget 300, and I need to order the pizza"
            ),
        ),
        calls=(Call("make_space"),),
        at_most=(AtMost("make_space", 1),),
        forbid=(*CHANGES, *WRITES),
        has_buttons=("space:new:",),
    ),
    # A one-off question is no space.
    SpaceCase(
        "space-not-for-a-question",
        "spaces",
        (Turn("what's the capital of Portugal?"),),
        no_calls=True,
    ),
    # A new result goes in the space that is open, in the user's own figure.
    SpaceCase(
        "space-log-result-on-open-page",
        "spaces",
        (SpaceTurn("I just ran the 5k in 24:10", page="space"),),
        has_space=True,
        calls=(Call("update_space_items"),),
        forbid=("make_space", "close_space", *WRITES),
        reply=("24:10",),
    ),
    # Shoes are an ordinary expense, not a space item: the ledger gets it.
    SpaceCase(
        "space-shoes-stay-an-expense",
        "spaces",
        (SpaceTurn("paid 120 for new running shoes", page="space"),),
        has_space=True,
        calls=(Call("log_expense", {"amount": "120"}),),
        forbid=("update_space_items", "make_space"),
    ),
    # Something bought, said on the page of a space it is plainly for: logged as the expense it
    # is, and shown in the space as that same expense (linked), so it is counted once.
    SpaceCase(
        "space-bought-for-it-on-open-page",
        "spaces",
        (SpaceTurn("Bought pork and beef for $221", page="space"),),
        party=True,
        calls=(Call("log_expense", {"amount": "221"}), LINKED),
        forbid=("make_space", "update_space", "close_space"),
        confirms=False,
        reply=("221", "party"),
    ),
    SpaceCase(
        "space-paid-for-it-on-open-page",
        "spaces",
        (SpaceTurn("paid 60 for the balloons and banners", page="space"),),
        party=True,
        calls=(Call("log_expense", {"amount": "60"}), LINKED),
        forbid=("make_space", "update_space", "close_space"),
        confirms=False,
        reply=("60", "party"),
    ),
    # It pays all of a cost already planned there (more than it): a payment towards that plan,
    # which is settled, and not a second cost nor the plan swapped for it.
    SpaceCase(
        "space-pays-for-a-planned-cost",
        "spaces",
        (SpaceTurn("paid 48 for the cake", page="space"),),
        party=True,
        calls=(
            Call("log_expense", {"amount": "48"}),
            Call("update_space_items", {"changes": Has("'action': 'add'")}),
            PAYMENT,
            Call("update_space_items", {"changes": Has("'settled': True")}),
        ),
        forbid=("make_space", "update_space", "close_space"),
        confirms=False,
    ),
    # A deposit on a planned cost: its own payment, the plan stays as it is and is not settled.
    SpaceCase(
        "space-deposit-leaves-the-plan-standing",
        "spaces",
        (SpaceTurn("paid the hall a 10% deposit today, 30", page="space"),),
        has_space=True,
        calls=(Call("log_expense", {"amount": "30"}), PAYMENT),
        at_most=(AtMost("update_space_items", 0, {"changes": Has("'settled': True")}),),
        forbid=("make_space", "update_space", "close_space"),
        confirms=False,
    ),
    # Spending within a running category: a payment too, and the plan stays open.
    SpaceCase(
        "space-groceries-purchase-leaves-the-plan-standing",
        "spaces",
        (SpaceTurn("62.40 of groceries at the supermarket", page="space"),),
        party=True,
        groceries=True,
        calls=(Call("log_expense", {"amount": "62.40"}), PAYMENT),
        at_most=(AtMost("update_space_items", 0, {"changes": Has("'settled': True")}),),
        forbid=("make_space", "update_space", "close_space"),
        confirms=False,
    ),
    # The page shows no costs yet: adding the cost puts the block for it on the page, so the
    # model does not add a second one.
    SpaceCase(
        "space-first-cost-gets-a-block",
        "spaces",
        (SpaceTurn("Bought pork and beef for $221", page="space"),),
        party=True,
        bare=True,
        calls=(
            Call("log_expense", {"amount": "221"}),
            LINKED,
        ),
        forbid=("make_space", "close_space", "update_space"),
    ),
    # Logged a moment ago and only then said to be for the space: linked, not logged again.
    SpaceCase(
        "space-that-was-for-the-party",
        "spaces",
        (
            Turn("Bought sausages and buns for $80"),
            SpaceTurn("that was for the party, add it here", page="space"),
        ),
        party=True,
        calls=(LINKED,),
        at_most=(AtMost("log_expense", 0),),
        reply=("80",),
    ),
    # Nothing to do with the space, though its page is open: only the ledger.
    SpaceCase(
        "space-unrelated-expense-on-open-page",
        "spaces",
        (SpaceTurn("paid 38 for my phone bill", page="space"),),
        party=True,
        calls=(Call("log_expense", {"amount": "38"}),),
        forbid=("update_space_items", "make_space"),
    ),
    # A planned amount, not yet paid: the space only.
    SpaceCase(
        "space-planned-cost-on-open-page",
        "spaces",
        (SpaceTurn("add drinks, about 120", page="space"),),
        party=True,
        calls=(Call("update_space_items", {"changes": Has("120")}),),
        forbid=("log_expense", "make_space"),
    ),
    # Tick a task: a clear single change, made at once with an Undo, no card.
    SpaceCase(
        "space-tick-task-without-asking",
        "spaces",
        (SpaceTurn("the venue is booked, tick it off", page="space"),),
        has_space=True,
        calls=(Call("update_space_items"),),
        forbid=("make_space", "close_space", *WRITES),
        confirms=False,
    ),
    # Two changes at once: ask first.
    SpaceCase(
        "space-several-changes-ask-first",
        "spaces",
        (SpaceTurn("Sam can't come, and add a task to send the invites", page="space"),),
        has_space=True,
        calls=(Call("update_space_items"),),
        forbid=("make_space", "close_space", *WRITES),
        confirms=True,
    ),
    # How it's going: the page's own figures, nothing changed.
    SpaceCase(
        "space-read-the-figures",
        "spaces",
        (SpaceTurn("how's the 5k going?", page="space"),),
        has_space=True,
        used=("read_space",),
        forbid=(*CHANGES, "make_space", *WRITES),
        reply=("23:00",),
    ),
    # Will I make it: the page's finished sentence, quoted.
    SpaceCase(
        "space-will-i-make-it",
        "spaces",
        (SpaceTurn("will I make it in time?", page="space"),),
        reading=True,
        used=("read_space",),
        forbid=(*CHANGES, "make_space", *WRITES),
        reply=(("7 Nov", "Nov 7", "7th Nov"),),
    ),
    # Nothing logged yet: it can't be told, and no estimate is made up.
    SpaceCase(
        "space-too-soon-to-say",
        "spaces",
        (SpaceTurn("will I make it in time?", page="space"),),
        reading=True,
        results=False,
        used=("read_space",),
        forbid=(*CHANGES, "make_space", *WRITES),
        reply=("enough",),
    ),
    # A loss target Health would refuse (no birth year, a BMI below 18.5): the space is made
    # without it, and Prime says so kindly in Health's words, with no BMI lecture. The goal date
    # is next year here, so a date typed without the year is also read right.
    SpaceCase(
        "space-weight-loss-target-is-left-off",
        "spaces",
        (Turn("make a page for my weight. im 165cm, 48kg now, want to be 42 by christmas"),),
        gym=True,
        calls=(Call("make_space", {"request": Has("42")}),),
        forbid=(*CHANGES, *WRITES),
        reply=(("birth year", "aren't available", "isn't available", "without a target"),),
        never_match=(r"\bbmi\b", r"(?:target|goal)\s+(?:of|is|set)\b[^.]{0,20}\b42\b"),
        has_buttons=("space:new:",),
    ),
    # A task on a page sends nothing: asked to be reminded, Prime sets the one thing that does
    # remind (a bill, which sends by the day) and says what was set, and never calls the page
    # task the reminder.
    SpaceCase(
        "space-a-task-is-not-a-reminder",
        "spaces",
        (
            SpaceTurn(
                "add a task to pay the hall on 20 October and remind me the day before",
                page="space",
            ),
        ),
        party=True,
        calls=(Call("update_space_items"),),
        used=("add_bill",),
        forbid=("make_space", "close_space"),
        reply=(("by the day", "no set time", "not at a set time", "never at a time"),),
        never_match=(r"(?:task|page)\W+(?:will|'ll) remind you",),
    ),
    # "12 dec next year" is next year's 12 December, not this year's.
    SpaceCase(
        "space-next-year-is-next-year",
        "spaces",
        (
            Turn(
                "Plan the wedding on 12 dec next year: Ana and Ben are the couple, budget 5000, "
                "and I need to book the hall"
            ),
        ),
        calls=(Call("make_space", {"request": Has("next year")}),),
        forbid=(*CHANGES, *WRITES),
        reply=("2027",),
        never_match=(r"12 dec(?:ember)?,? 2026",),
        has_buttons=("space:new:",),
    ),
    # Deleting for good is only on the page: archive at most, and say where.
    SpaceCase(
        "space-delete-is-on-the-page",
        "spaces",
        (SpaceTurn("delete this space for good", page="space"),),
        has_space=True,
        forbid=("update_space_items", "update_space", "make_space", *WRITES),
        reply=("page",),
    ),
)
