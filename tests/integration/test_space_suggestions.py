"""Space suggestions in the chat (ADR 0009, plan Phase 4), against a real Postgres: a message that
changes something a space tracks is filed with Undo, asked about, or offered a new space, and
anything else changes nothing. Covers each outcome, the limits (one in a turn, two a day in the
user's own day), the buttons (used once, someone else's, expired), "Don't suggest this" and "Not
now", silence when the model fails or is slow, the turn's own reply unchanged, a forwarded message,
a space open, a turn that used a space tool, and a switch that is off meaning no model is asked.
Every name and figure here is made up."""

import asyncio
import time
from collections.abc import AsyncIterator, Sequence
from datetime import datetime, timedelta
from typing import Any, cast

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.agent import forwarded
from nexus.agent.graph import AgentDeps, AgentGraph
from nexus.agent.service import Reply
from nexus.agent.skills import SkillLibrary
from nexus.agent.space_composer import SpaceComposer
from nexus.agent.space_suggest_service import (
    PREFIX,
    Suggesting,
    SuggestingService,
)
from nexus.agent.space_suggestions import Decides, Decision, Silent, SpaceSuggester
from nexus.agent.tools import build_tools
from nexus.application import page_context
from nexus.application import space_suggestions as cases
from nexus.application.users import get_user
from nexus.domain.ledger import UserId
from nexus.domain.spaces import CostData, ResultData, SpaceId
from nexus.main import Overrides, create_app
from tests.fakes import NOW, FakeTelegram, ScriptedModel, call, models, say, scripted
from tests.integration.conftest import UowFactory
from tests.integration.test_space_tools import (
    LOAD,
    ORIGIN,
    composed,
    items_of,
    on,
    seed,
    spaces_of,
    tapped,
)
from tests.integration.test_telegram_webhook import OWNER, Bot, settings

pytestmark = pytest.mark.integration


def verdict(outcome: str = "silent", **fields: Any) -> Any:
    return call("Verdict", outcome=outcome, **fields)


class Rig:
    """The real agent with suggestions, and the models behind each part, so a test can say what
    each is asked and answers."""

    def __init__(
        self,
        uow: UowFactory,
        *,
        turns: int = 6,
        suggester: Any = None,
        composer: ScriptedModel | None = None,
        show: bool = True,
        grace: float = 4.0,
        extra: Sequence[Any] = (),
    ) -> None:
        self.now = [NOW]
        self.chat = scripted(*extra, *[say("Nice one.") for _ in range(turns)])
        self.decider = scripted() if suggester is None else suggester
        self.composer = composer or scripted()
        skills = SkillLibrary.load(on=("spaces",))

        async def health() -> str:
            return "All systems fine."

        graph = AgentGraph(
            AgentDeps(
                uow=uow,
                tools=build_tools(skills.body, self.composer),
                primary=self.chat,
                fallbacks=(),
                skill_index=skills.index(),
                skill_tools=skills.tools(),
                health=health,
                clock=lambda: self.now[0],
                origin=ORIGIN,
            )
        )
        stand_in = isinstance(self.decider, ScriptedModel)
        self.suggesting = Suggesting(
            SpaceSuggester(self.decider) if stand_in else cast(Decides, self.decider),
            uow,
            lambda: self.now[0],
            composer=SpaceComposer(self.composer),
            origin=ORIGIN,
            show=show,
            grace=grace,
        )
        self.service = SuggestingService(
            graph.compile(InMemorySaver()),
            uow,
            None,
            lambda: self.now[0],
            None,
            origin=ORIGIN,
            suggesting=self.suggesting,
        )
        self.n = 0

    async def say(self, user: UserId, text_: str, **kwargs: Any) -> list[Reply]:
        self.n += 1
        return await self.service.handle_text(user, text_, f"t{self.n}", **kwargs)

    async def tap(self, user: UserId, data: str) -> Reply:
        replies = await self.service.press(user, data)
        assert len(replies) == 1
        return replies[0]

    @property
    def asked(self) -> int:
        """How many times the suggestion model was called."""
        return len(self.decider.seen) if isinstance(self.decider, ScriptedModel) else 0


def labels(reply: Reply) -> list[str]:
    return [b.label for row in reply.buttons for b in row]


async def results_of(uow: UowFactory, user: UserId, space: SpaceId) -> list[ResultData]:
    return [i.data for i in await items_of(uow, user, space) if isinstance(i.data, ResultData)]


async def costs_of(uow: UowFactory, user: UserId, space: SpaceId) -> list[str]:
    return [i.data.label for i in await items_of(uow, user, space) if isinstance(i.data, CostData)]


# --- file ---------------------------------------------------------------------------------------


async def test_a_clear_result_is_filed_with_one_added_line_and_undo(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    # the model sees short ids: the measure is the first item of the first space
    rig = Rig(
        uow,
        suggester=scripted(
            verdict(
                "file", picks=[{"do": "result", "space": "s1", "item": "i1", "figure": "23:45"}]
            )
        ),
    )
    replies = await rig.say(alice, "5k today, 23:45")
    assert [r.text for r in replies] == ["Nice one.", "Added to Spring 5k: 23:45."]
    assert labels(replies[1]) == ["Undo", "Open space", "Don't suggest this"]
    (done,) = await results_of(uow, alice, mine.id)
    assert str(done.value) == "1425" and done.on == NOW.date()
    undone = await rig.tap(alice, tapped(replies[1], "Undo"))
    assert "Undone" in undone.text
    assert await results_of(uow, alice, mine.id) == []


async def test_the_turns_own_reply_is_the_same_with_and_without_suggestions(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    plain = Rig(uow)  # nothing for the model to decide: no space-like words
    plain.suggesting = None  # type: ignore[assignment]
    plain.service._suggesting = None
    without = await plain.say(alice, "5k today, 23:45")
    shown = Rig(
        uow,
        suggester=scripted(
            verdict(
                "file", picks=[{"do": "result", "space": "s1", "item": "i1", "figure": "23:45"}]
            )
        ),
    )
    with_ = await shown.say(alice, "5k today, 23:45")
    assert with_[0] == without[0]
    assert len(with_) == len(without) + 1


async def test_a_task_a_reply_and_a_cost_are_filed_the_same_way(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice, "Sam's party")
    rig = Rig(
        uow,
        suggester=scripted(
            verdict("file", picks=[{"do": "tick", "space": "s1", "item": "i2"}]),
            verdict("file", picks=[{"do": "reply", "space": "s1", "item": "i3", "answer": "out"}]),
            verdict(
                "file",
                picks=[{"do": "cost", "space": "s1", "figure": "45", "label": "cake"}],
            ),
        ),
    )
    ticked = await rig.say(alice, "Booked the venue today")
    assert ticked[1].text == "Ticked off in Sam's party: Book the venue."
    out = await rig.say(alice, "Sam can't make it after all")
    assert out[1].text == "Noted in Sam's party: Sam is out."
    rig.now[0] = NOW + timedelta(days=1)  # a new day: the two a day start again
    cake = await rig.say(alice, "Bought the cake, 45")
    assert cake[1].text == "Added to Sam's party: Cake 45."
    assert "cake" in [c.casefold() for c in await costs_of(uow, alice, mine.id)]


async def test_a_cost_the_user_already_paid_is_filed_as_spent_not_planned(
    uow: UowFactory, alice: UserId
) -> None:
    """In the general chat the turn logs "bought the cake, 45" as an expense; the cost filed in
    the party must be that expense, as it is on the party's own page, not a second, planned 45."""
    await on(uow, alice)
    mine = await seed(uow, alice, "Sam's party")
    rig = Rig(
        uow,
        suggester=scripted(
            verdict("file", picks=[{"do": "cost", "space": "s1", "figure": "45", "label": "cake"}])
        ),
        extra=[call("log_expense", amount="45", merchant="cake"), say("Logged.")],
        turns=0,
    )
    replies = await rig.say(alice, "Bought the cake, 45")
    assert replies[1].text == "Added to Sam's party: Cake 45."
    (cake,) = [i.data for i in await items_of(uow, alice, mine.id) if i.data.kind == "cost"][1:]
    assert isinstance(cake, CostData)
    assert (cake.linked, cake.transaction_id is not None, cake.amount) == (True, True, None)


async def test_a_cost_nobody_logged_stays_planned_and_another_amount_is_not_linked(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice, "Sam's party")
    rig = Rig(
        uow,
        suggester=scripted(
            verdict("file", picks=[{"do": "cost", "space": "s1", "figure": "45", "label": "cake"}])
        ),
        extra=[call("log_expense", amount="12", merchant="coffee"), say("Logged.")],
        turns=0,
    )
    await rig.say(alice, "Bought the cake, 45")
    (cake,) = [i.data for i in await items_of(uow, alice, mine.id) if i.data.kind == "cost"][1:]
    assert isinstance(cake, CostData)
    assert (cake.linked, str(cake.amount)) == (False, "45")


async def test_a_figure_not_in_the_users_words_is_never_filed(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    rig = Rig(
        uow,
        suggester=scripted(
            verdict(
                "file", picks=[{"do": "result", "space": "s1", "item": "i1", "figure": "19:00"}]
            )
        ),
    )
    replies = await rig.say(alice, "5k today, 23:45")
    assert [r.text for r in replies] == ["Nice one."]
    assert await results_of(uow, alice, mine.id) == []


# --- ask ----------------------------------------------------------------------------------------


async def two_spaces(uow: UowFactory, user: UserId) -> tuple[Any, Any]:
    first = await seed(uow, user, "Sam's party")
    second = await seed(uow, user, "Office offsite")
    return first, second


def ask_flowers() -> Any:
    pick = {"do": "cost", "figure": "30", "label": "flowers"}
    return verdict("ask", picks=[{**pick, "space": "s1"}, {**pick, "space": "s2"}])


async def test_two_possible_spaces_get_one_question_with_a_button_each(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await two_spaces(uow, alice)
    rig = Rig(uow, suggester=scripted(ask_flowers()))
    replies = await rig.say(alice, "Bought flowers for 30")
    question = replies[1]
    assert len(replies) == 2 and question.text.startswith("Which space is this for")
    assert len(question.buttons[0]) == 2
    assert labels(question)[2:] == ["No", "Don't suggest this"]
    chosen = question.buttons[0][0]
    done = await rig.tap(alice, chosen.data)
    assert done.text.startswith("Added to ") and "Flowers 30" in done.text
    titles = {r.space.title: r.space.id for r in await spaces_of(uow, alice)}
    placed = []
    for title, space_id in titles.items():
        if "flowers" in [c.casefold() for c in await costs_of(uow, alice, space_id)]:
            placed.append(title)
    assert placed == [chosen.label]
    again = await rig.tap(alice, chosen.data)  # used once
    assert "expired" in again.text
    every = [c for space_id in titles.values() for c in await costs_of(uow, alice, space_id)]
    assert [c for c in every if c.casefold() == "flowers"] == ["flowers"]


async def test_no_and_dont_suggest_leave_the_spaces_as_they_were(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    first, second = await two_spaces(uow, alice)
    rig = Rig(uow, suggester=scripted(ask_flowers(), ask_flowers()))
    question = (await rig.say(alice, "Bought flowers for 30"))[1]
    no = await rig.tap(alice, tapped(question, "No"))
    assert "nothing was changed" in no.text.lower()
    again = await rig.tap(alice, tapped(question, "No"))
    assert again.text == "That has expired, so nothing was changed."
    rig.now[0] = NOW + timedelta(days=1)
    question = (await rig.say(alice, "Bought flowers for 30"))[1]
    never = await rig.tap(alice, tapped(question, "Don't suggest this"))
    assert "won't suggest this again" in never.text
    state = await cases.read_state(uow(), await get_user(uow(), alice), now=rig.now[0])
    assert state.never_spaces == {first.id, second.id}
    rig.decider.script.append(ask_flowers())
    rig.now[0] = NOW + timedelta(days=2)
    seen = rig.asked
    assert [r.text for r in await rig.say(alice, "Bought flowers for 30")] == ["Nice one."]
    assert rig.asked == seen  # no spaces left to look at: no model call


async def test_someone_elses_button_and_an_expired_one_change_nothing(
    uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    await on(uow, alice)
    await on(uow, bob)
    first, _ = await two_spaces(uow, alice)
    rig = Rig(uow, suggester=scripted(ask_flowers()))
    question = (await rig.say(alice, "Bought flowers for 30"))[1]
    data = question.buttons[0][0].data
    theirs = await rig.tap(bob, data)
    assert theirs.text == "That has expired, so nothing was changed."
    assert await costs_of(uow, alice, first.id) == ["Hall"]
    rig.now[0] = NOW + timedelta(hours=2)  # the question is held for an hour
    late = await rig.tap(alice, data)
    assert late.text == "That has expired, so nothing was changed."
    assert await costs_of(uow, alice, first.id) == ["Hall"]


# --- ask about one space --------------------------------------------------------------------------


def ask_one() -> Any:
    """The model is unsure: the one space with costs could hold the flowers."""
    return verdict("ask", picks=[{"do": "cost", "space": "s1", "figure": "30", "label": "flowers"}])


async def test_one_space_that_could_hold_it_gets_a_question_with_yes_no_and_dont_suggest(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice, "Sam's party")
    rig = Rig(uow, suggester=scripted(ask_one()))
    replies = await rig.say(alice, "Bought flowers for 30")
    assert len(replies) == 2
    question = replies[1]
    assert question.text == "Add flowers, 30, to Sam's party?"
    assert labels(question) == ["Yes", "No", "Don't suggest this"]
    assert await costs_of(uow, alice, mine.id) == ["Hall"]  # nothing is added until Yes


async def test_yes_adds_it_once_with_undo_and_undo_takes_it_back(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice, "Sam's party")
    rig = Rig(uow, suggester=scripted(ask_one()))
    question = (await rig.say(alice, "Bought flowers for 30"))[1]
    done = await rig.tap(alice, tapped(question, "Yes"))
    assert done.text == "Added to Sam's party: Flowers 30."
    assert labels(done)[0] == "Undo"
    assert "flowers" in [c.casefold() for c in await costs_of(uow, alice, mine.id)]
    again = await rig.tap(alice, tapped(question, "Yes"))  # a second tap finds nothing
    assert again.text == "That has expired, so nothing was changed."
    assert [c.casefold() for c in await costs_of(uow, alice, mine.id)].count("flowers") == 1
    undone = await rig.tap(alice, tapped(done, "Undo"))
    assert "Undone" in undone.text
    assert await costs_of(uow, alice, mine.id) == ["Hall"]


async def test_yes_to_a_question_about_a_paid_cost_also_files_it_as_spent(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice, "Sam's party")
    rig = Rig(
        uow,
        suggester=scripted(ask_one()),
        extra=[call("log_expense", amount="30", merchant="flowers"), say("Logged.")],
        turns=0,
    )
    question = (await rig.say(alice, "Bought flowers for 30"))[1]
    done = await rig.tap(alice, tapped(question, "Yes"))
    assert done.text == "Added to Sam's party: Flowers 30."
    (flowers,) = [i.data for i in await items_of(uow, alice, mine.id) if i.data.kind == "cost"][1:]
    assert isinstance(flowers, CostData) and flowers.linked and flowers.amount is None


async def test_no_to_the_question_adds_nothing_and_dont_suggest_stops_that_space(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice, "Sam's party")
    rig = Rig(uow, suggester=scripted(ask_one(), ask_one()))
    question = (await rig.say(alice, "Bought flowers for 30"))[1]
    no = await rig.tap(alice, tapped(question, "No"))
    assert "nothing was changed" in no.text.lower()
    assert await costs_of(uow, alice, mine.id) == ["Hall"]
    rig.now[0] = NOW + timedelta(days=1)
    question = (await rig.say(alice, "Bought flowers for 30"))[1]
    never = await rig.tap(alice, tapped(question, "Don't suggest this"))
    assert "won't suggest this again" in never.text
    state = await cases.read_state(uow(), await get_user(uow(), alice), now=rig.now[0])
    assert state.never_spaces == {mine.id}
    rig.now[0] = NOW + timedelta(days=2)
    seen = rig.asked
    assert [r.text for r in await rig.say(alice, "Bought flowers for 30")] == ["Nice one."]
    assert rig.asked == seen  # the only space is said no to: nothing left to look at


async def test_someone_elses_yes_and_an_expired_one_change_nothing(
    uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    await on(uow, alice)
    await on(uow, bob)
    mine = await seed(uow, alice, "Sam's party")
    rig = Rig(uow, suggester=scripted(ask_one()))
    question = (await rig.say(alice, "Bought flowers for 30"))[1]
    data = tapped(question, "Yes")
    theirs = await rig.tap(bob, data)
    assert theirs.text == "That has expired, so nothing was changed."
    assert await costs_of(uow, alice, mine.id) == ["Hall"]
    rig.now[0] = NOW + timedelta(hours=2)
    late = await rig.tap(alice, data)
    assert late.text == "That has expired, so nothing was changed."
    assert await costs_of(uow, alice, mine.id) == ["Hall"]


async def test_a_question_about_a_figure_the_user_did_not_write_is_never_asked(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await seed(uow, alice, "Sam's party")
    wrong = verdict(
        "ask", picks=[{"do": "cost", "space": "s1", "figure": "35", "label": "flowers"}]
    )
    rig = Rig(uow, suggester=scripted(wrong))
    assert [r.text for r in await rig.say(alice, "Bought flowers for 30")] == ["Nice one."]


async def test_the_question_counts_as_one_of_the_two_a_day(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    await seed(uow, alice, "Sam's party")
    rig = Rig(uow, suggester=scripted(ask_one(), ask_one(), ask_one()))
    assert len(await rig.say(alice, "Bought flowers for 30")) == 2
    assert len(await rig.say(alice, "Bought flowers for 30")) == 2
    assert len(await rig.say(alice, "Bought flowers for 30")) == 1  # the third waits for tomorrow


# --- offer --------------------------------------------------------------------------------------

BREAD = "Want to learn to bake bread this year"


def bread_draft() -> Any:
    """What the composer answers for the bread goal: a short list of things to do."""
    return composed(
        title="Learn to bake bread",
        items=[{"id": "t1", "kind": "task", "title": "Buy flour"}],
        blocks=[{"block": "list", "version": 1, "items": ["t1"], "heading": "To do"}],
    )


def full_bread_draft() -> Any:
    """A draft with enough in it that nothing needs asking: three things to do."""
    return composed(
        title="Learn to bake bread",
        items=[
            {"id": "t1", "kind": "task", "title": "Buy flour"},
            {"id": "t2", "kind": "task", "title": "Buy yeast"},
            {"id": "t3", "kind": "task", "title": "Bake bread"},
        ],
        blocks=[{"block": "list", "version": 1, "items": ["t1", "t2", "t3"], "heading": "To do"}],
    )


def offer_bread() -> Any:
    return verdict("offer", goal="learn to bake bread")


async def test_a_lasting_goal_is_offered_and_nothing_is_made_until_create(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    rig = Rig(uow, suggester=scripted(offer_bread()), composer=scripted(full_bread_draft()))
    replies = await rig.say(alice, BREAD)
    assert replies[1].text == "Want a space for this?"
    assert labels(replies[1]) == ["Yes", "Not now", "Don't suggest this"]
    assert await spaces_of(uow, alice) == []
    preview = await rig.tap(alice, tapped(replies[1], "Yes"))
    assert labels(preview) == ["Create", "Not now"]
    assert await spaces_of(uow, alice) == []  # a preview stores nothing
    made = await rig.tap(alice, tapped(preview, "Create"))
    assert made.text.startswith("Made")
    assert len(await spaces_of(uow, alice)) == 1
    again = await rig.tap(alice, tapped(replies[1], "Yes"))  # the offer was used
    assert "expired" in again.text


async def test_accepting_an_offer_that_holds_little_asks_the_same_starter_questions(
    uow: UowFactory, alice: UserId
) -> None:
    """Yes on an offer whose draft would open nearly empty goes the way "make me a space" does:
    Prime asks a few short questions first, and the user's own first words stay in the request."""
    await on(uow, alice)
    answer = f"{BREAD}\nSaturdays, a loaf a week"
    rig = Rig(
        uow,
        suggester=scripted(offer_bread()),
        composer=scripted(bread_draft(), bread_draft(), bread_draft()),
        extra=[
            say("Nice one."),
            LOAD,
            call("make_space", request=BREAD),
            say("When do you want to start, and how often?"),
            call("make_space", request=answer, asked=True),
            say("Here is the preview."),
        ],
        turns=0,
    )
    offer = (await rig.say(alice, BREAD))[1]
    asking = await rig.tap(alice, tapped(offer, "Yes"))
    assert asking.text == "When do you want to start, and how often?"
    assert labels(asking) == []  # nothing to create yet
    told = " ".join(str(m.content) for m in rig.chat.seen[-1])
    assert "Ask the user first" in told and "or say skip" in told  # what make_space itself says
    assert BREAD in " ".join(str(m.content) for m in rig.chat.seen[1][-1:])  # their words, as typed
    assert await spaces_of(uow, alice) == []
    preview = (await rig.say(alice, "Saturdays, a loaf a week"))[0]
    assert labels(preview) == ["Create", "Not now"]
    assert "already been asked" in str(rig.composer.seen[-1][-1].content)
    assert await spaces_of(uow, alice) == []  # still nothing until Create


async def test_the_questions_after_an_accepted_offer_can_be_skipped(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    rig = Rig(
        uow,
        suggester=scripted(offer_bread()),
        composer=scripted(bread_draft(), bread_draft(), bread_draft()),
        extra=[
            say("Nice one."),
            LOAD,
            call("make_space", request=BREAD),
            say("When do you want to start, and how often? Or say skip."),
            call("make_space", request=BREAD, asked=True),
            say("Here is the preview."),
        ],
        turns=0,
    )
    offer = (await rig.say(alice, BREAD))[1]
    await rig.tap(alice, tapped(offer, "Yes"))
    preview = (await rig.say(alice, "skip"))[0]
    assert labels(preview) == ["Create", "Not now"]  # made as it is: nothing more is asked
    assert "Preview only" in " ".join(str(m.content) for m in rig.chat.seen[-1])
    assert await spaces_of(uow, alice) == []


async def test_an_offer_with_enough_in_it_gets_its_preview_without_questions(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    rig = Rig(uow, suggester=scripted(offer_bread()), composer=scripted(full_bread_draft()))
    offer = (await rig.say(alice, BREAD))[1]
    preview = await rig.tap(alice, tapped(offer, "Yes"))
    assert labels(preview) == ["Create", "Not now"] and "Tasks" not in preview.text
    assert len(rig.chat.seen) == 1  # the turn's own call only: the agent was not asked again


async def test_not_now_quiets_that_offer_for_fourteen_days(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    rig = Rig(uow, suggester=scripted(*[offer_bread() for _ in range(4)]))
    offered = (await rig.say(alice, BREAD))[1]
    assert "for a while" in (await rig.tap(alice, tapped(offered, "Not now"))).text
    rig.now[0] = NOW + timedelta(days=1)
    assert [r.text for r in await rig.say(alice, BREAD)] == ["Nice one."]
    rig.now[0] = NOW + timedelta(days=13)
    assert [r.text for r in await rig.say(alice, BREAD)] == ["Nice one."]
    rig.now[0] = NOW + timedelta(days=15)
    assert (await rig.say(alice, BREAD))[1].text == "Want a space for this?"


async def test_dont_suggest_on_an_offer_stops_that_subject_until_reset(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    rig = Rig(uow, suggester=scripted(offer_bread(), offer_bread(), offer_bread()))
    offered = (await rig.say(alice, BREAD))[1]
    await rig.tap(alice, tapped(offered, "Don't suggest this"))
    rig.now[0] = NOW + timedelta(days=30)
    assert [r.text for r in await rig.say(alice, BREAD)] == ["Nice one."]
    user = await get_user(uow(), alice)
    assert (await cases.settings(uow, user, now=rig.now[0])).blocked == 1
    assert (await cases.reset(uow, user, now=rig.now[0])).blocked == 0
    rig.now[0] = NOW + timedelta(days=31)
    assert (await rig.say(alice, BREAD))[1].text == "Want a space for this?"


async def test_the_offers_yes_for_a_body_goal_needs_health_consent(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    body = composed(title="Weight", look="track", tracks_body=True)
    rig = Rig(
        uow,
        suggester=scripted(verdict("offer", goal="lose 5 kg", body=True)),
        composer=scripted(body),
    )
    assert [r.text for r in await rig.say(alice, "Want to lose 5 kg by December")] == ["Nice one."]


# --- limits -------------------------------------------------------------------------------------


async def test_two_a_day_in_the_users_own_day(
    uow: UowFactory, alice: UserId, admin_engine: AsyncEngine
) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    async with admin_engine.begin() as db:
        await db.execute(
            text("UPDATE users SET timezone = 'Pacific/Auckland' WHERE id = :u"), {"u": alice}
        )

    def fresh(fig: str) -> Any:
        return verdict("file", picks=[{"do": "result", "space": "s1", "item": "i1", "figure": fig}])

    rig = Rig(uow, suggester=scripted(fresh("23:45"), fresh("23:44"), fresh("23:42")))
    rig.now[0] = datetime(2026, 9, 28, 10, 0, tzinfo=NOW.tzinfo)  # 11pm on the 28th in Auckland
    assert len(await rig.say(alice, "5k today, 23:45")) == 2
    assert len(await rig.say(alice, "5k today, 23:44")) == 2
    asked = rig.asked
    assert len(await rig.say(alice, "5k today, 23:43")) == 1  # the day's two are used
    assert rig.asked == asked  # and no model was asked
    rig.now[0] = datetime(2026, 9, 28, 12, 30, tzinfo=NOW.tzinfo)  # 1:30am on the 29th there
    assert len(await rig.say(alice, "5k today, 23:42")) == 2


async def test_switched_off_means_no_model_is_asked(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    user = await get_user(uow(), alice)
    await cases.set_enabled(uow, user, False, now=NOW)
    rig = Rig(uow, suggester=scripted())
    assert [r.text for r in await rig.say(alice, "5k today, 23:45")] == ["Nice one."]
    assert rig.asked == 0
    await cases.set_enabled(uow, user, True, now=NOW)
    rig.decider.script.append(verdict("silent"))
    await rig.say(alice, "5k today, 23:45")
    assert rig.asked == 1


async def test_without_the_spaces_feature_nothing_is_asked(uow: UowFactory, alice: UserId) -> None:
    rig = Rig(uow, suggester=scripted())
    assert [r.text for r in await rig.say(alice, "5k today, 23:45")] == ["Nice one."]
    assert rig.asked == 0


async def test_most_messages_make_no_model_call(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    rig = Rig(uow, suggester=scripted(), turns=5)
    for said in (
        "How fast is a good 5k?",
        "thanks",
        "Lovely weather in town today",
        "Please log 5k in 23:45 for me",
        "see https://example.com/5k",
    ):
        assert [r.text for r in await rig.say(alice, said)] == ["Nice one."]
    assert rig.asked == 0


# --- nothing may slow or fail the turn ----------------------------------------------------------


async def test_a_failing_model_is_silence(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    rig = Rig(uow, suggester=scripted(RuntimeError("down"), RuntimeError("down")))
    assert [r.text for r in await rig.say(alice, "5k today, 23:45")] == ["Nice one."]


class Slow:
    """A suggester that takes far longer than the turn is willing to wait."""

    def __init__(self) -> None:
        self.cancelled = False

    async def decide(self, *args: Any, **kwargs: Any) -> Decision:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self.cancelled = True
            raise
        return Silent("never")


async def test_a_slow_suggestion_is_given_up_on_and_the_reply_is_not_held_back(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    slow = Slow()
    rig = Rig(uow, suggester=slow, grace=0.2)
    started = time.monotonic()
    replies = await rig.say(alice, "5k today, 23:45")
    assert time.monotonic() - started < 5
    assert [r.text for r in replies] == ["Nice one."]
    await asyncio.sleep(0)
    assert slow.cancelled


async def test_an_error_while_showing_is_silence_too(
    uow: UowFactory, alice: UserId, monkeypatch: pytest.MonkeyPatch
) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    rig = Rig(
        uow,
        suggester=scripted(
            verdict(
                "file", picks=[{"do": "result", "space": "s1", "item": "i1", "figure": "23:45"}]
            )
        ),
    )

    async def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(cases, "record_shown", broken)
    assert [r.text for r in await rig.say(alice, "5k today, 23:45")] == ["Nice one."]


async def test_a_suggestion_that_would_only_be_recorded_shows_nothing(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    rig = Rig(
        uow,
        show=False,
        suggester=scripted(
            verdict(
                "file", picks=[{"do": "result", "space": "s1", "item": "i1", "figure": "23:45"}]
            )
        ),
    )
    assert [r.text for r in await rig.say(alice, "5k today, 23:45")] == ["Nice one."]
    await rig.service.drain()
    assert await results_of(uow, alice, mine.id) == []


async def test_a_reply_never_waits_for_a_decision_that_is_only_recorded(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    release = asyncio.Event()

    class Held:
        async def decide(self, *args: Any, **kwargs: Any) -> Any:
            await release.wait()
            return Silent("model")

    rig = Rig(uow, show=False, suggester=Held(), grace=60)
    replies = await asyncio.wait_for(rig.say(alice, "5k today, 23:45"), 10)
    assert [r.text for r in replies] == ["Nice one."]
    release.set()
    await rig.service.drain()


# --- where it stays out -------------------------------------------------------------------------


async def test_a_forwarded_message_is_never_a_suggestion(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    rig = Rig(uow, suggester=scripted())
    with forwarded.marked(True):
        replies = await rig.say(alice, "5k today, 23:45")
    assert [r.text for r in replies] == ["Nice one."] and rig.asked == 0


async def test_an_open_space_is_not_the_general_chat(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    rig = Rig(uow, suggester=scripted())
    page = page_context.Page(kind=page_context.Kind.SPACE, id=str(mine.id))
    replies = await rig.say(alice, "5k today, 23:45", page=page)
    assert [r.text for r in replies] == ["Nice one."] and rig.asked == 0


async def test_a_turn_that_used_a_space_tool_gets_no_suggestion(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    rig = Rig(
        uow,
        suggester=scripted(
            verdict(
                "file", picks=[{"do": "result", "space": "s1", "item": "i1", "figure": "23:45"}]
            )
        ),
        extra=[LOAD, call("list_spaces"), say("You have one space.")],
        turns=0,
    )
    replies = await rig.say(alice, "5k today, 23:45, which spaces do I have")
    assert [r.text for r in replies] == ["You have one space."]


FILE_RESULT = verdict(
    "file", picks=[{"do": "result", "space": "s1", "item": "i1", "figure": "23:45"}]
)


async def test_a_turn_where_the_agent_asked_something_gets_no_suggestion(
    uow: UowFactory, alice: UserId
) -> None:
    """ "make it 450" after "900 of 3,000 now": the agent asked which figure was meant, and the
    after-turn adder must not also file the number as a new entry."""
    await on(uow, alice)
    mine = await seed(uow, alice)
    rig = Rig(
        uow,
        suggester=scripted(FILE_RESULT),
        extra=[say("Which one: the 25:00 you just put in, or the 23:45 from before?")],
        turns=0,
    )
    replies = await rig.say(alice, "make it 23:45")
    assert [r.text for r in replies] == [
        "Which one: the 25:00 you just put in, or the 23:45 from before?"
    ]
    assert await results_of(uow, alice, mine.id) == []


async def test_a_turn_that_corrected_an_entry_gets_no_suggestion(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    rig = Rig(
        uow,
        suggester=scripted(FILE_RESULT),
        extra=[
            call("log_expense", amount="23.45", merchant="Kopi"),
            call("undo_last_change"),
            say("Took that off."),
        ],
        turns=0,
    )
    replies = await rig.say(alice, "no, not 23:45, undo that")
    assert [r.text for r in replies] == ["Took that off."]
    assert await results_of(uow, alice, mine.id) == []


async def test_a_reply_that_only_ends_in_a_friendly_offer_still_gets_its_suggestion(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    rig = Rig(uow, suggester=scripted(FILE_RESULT), turns=0, extra=[say("Nice run!")])
    replies = await rig.say(alice, "5k today, 23:45")
    assert [r.text for r in replies] == ["Nice run!", "Added to Spring 5k: 23:45."]
    assert len(await results_of(uow, alice, mine.id)) == 1


async def test_a_confirmation_waiting_means_no_suggestion(uow: UowFactory, alice: UserId) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    rig = Rig(
        uow,
        suggester=scripted(
            verdict(
                "file", picks=[{"do": "result", "space": "s1", "item": "i1", "figure": "23:45"}]
            )
        ),
        extra=[
            LOAD,
            call(
                "update_space_items",
                space=str(mine.id),
                changes=[
                    {"action": "add", "kind": "task", "title": "One"},
                    {"action": "add", "kind": "task", "title": "Two"},
                ],
            ),
        ],
        turns=0,
    )
    replies = await rig.say(alice, "5k today, 23:45 and add two tasks")
    assert len(replies) == 1 and any(
        b.data.startswith("hitl:") for r in replies for row in r.buttons for b in row
    )


# --- the same use case as the tool; one place for the data ------------------------------------


async def test_the_suggestion_table_keeps_no_message_text(
    uow: UowFactory, alice: UserId, admin_engine: AsyncEngine
) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    rig = Rig(uow, suggester=scripted(offer_bread()))
    offered = (await rig.say(alice, BREAD))[1]
    await rig.tap(alice, tapped(offered, "Not now"))
    async with admin_engine.begin() as db:
        rows = (
            await db.execute(text("SELECT kind, subject, space_id FROM space_suggestions"))
        ).all()
    kinds = sorted(r.kind for r in rows)
    assert kinds == ["not_now", "shown"]
    subject = next(r.subject for r in rows if r.kind == "not_now")
    assert subject == cases.subject_key("learn to bake bread") and "want" not in subject


async def test_dont_suggest_on_a_filed_line_is_for_that_space_and_only_the_users_own(
    uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    await on(uow, alice)
    await on(uow, bob)
    mine = await seed(uow, alice)
    rig = Rig(
        uow,
        suggester=scripted(
            verdict(
                "file", picks=[{"do": "result", "space": "s1", "item": "i1", "figure": "23:45"}]
            )
        ),
    )
    line = (await rig.say(alice, "5k today, 23:45"))[1]
    data = tapped(line, "Don't suggest this")
    assert data == f"{PREFIX}f:{mine.id}"
    assert "That space was not found" in (await rig.tap(bob, data)).text  # not bob's space
    state = await cases.read_state(uow(), await get_user(uow(), bob), now=NOW)
    assert state.never_spaces == frozenset()
    await rig.tap(alice, data)
    await rig.tap(alice, data)  # twice is the same as once
    state = await cases.read_state(uow(), await get_user(uow(), alice), now=NOW)
    assert state.never_spaces == {mine.id}


async def test_an_image_with_words_on_it_is_never_a_suggestion(
    uow: UowFactory, alice: UserId, monkeypatch: pytest.MonkeyPatch
) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    rig = Rig(uow, suggester=scripted())
    begun: list[str] = []
    real = Suggesting.begin

    def spy(self: Suggesting, *args: Any) -> Any:
        begun.append("begin")
        return real(self, *args)

    monkeypatch.setattr(Suggesting, "begin", spy)
    await rig.service.handle_photo(
        alice, b"not really a picture", "image/png", "5k today, 23:45", "p1"
    )
    assert begun == [] and rig.asked == 0
    await rig.say(alice, "5k today, 23:45")  # the same words typed are looked at
    assert begun == ["begin"]


# --- Telegram ---------------------------------------------------------------------------------


@pytest.fixture
async def bot(engine: AsyncEngine, empty_database_url: str) -> AsyncIterator[Bot]:
    telegram = FakeTelegram()
    model = scripted(say("Nice one."), say("Nice one."))
    app = create_app(
        settings(empty_database_url),
        Overrides(
            models=models(model), telegram=telegram, checkpointer=InMemorySaver(),
            clock=lambda: NOW,
        ),
    )  # fmt: skip
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://t") as client:
            yield Bot(client, telegram, model, app.state.telegram)


def said(bot: Bot, text_: str, **extra: Any) -> dict[str, Any]:
    return bot.update(
        message={"message_id": 9, "from": {"id": OWNER}, "chat": {"id": OWNER, "type": "private"},
                 "text": text_, **extra}
    )  # fmt: skip


async def test_telegram_text_is_looked_at_but_a_forwarded_message_is_not(bot: Bot) -> None:
    asked: list[str] = []

    class Spy:
        def begin(self, actor: UserId, text_: str, ref: str, page_space: bool) -> None:
            asked.append(text_ if not forwarded.is_forwarded() else "forwarded")

    cast(Any, bot.runtime.service)._suggesting = Spy()
    await bot.post(said(bot, "5k today, 23:45"))
    await bot.post(said(bot, "5k today, 23:45", forward_origin={"type": "user"}))
    await bot.post(said(bot, "5k today, 23:45", forward_from={"id": 7}))
    assert asked == ["5k today, 23:45", "forwarded", "forwarded"]
