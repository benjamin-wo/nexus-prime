"""Prime keeps its space tools while the user works in a space: open on the space's page they are
always offered (with the skill's instructions when it is not loaded), and in a chat with no page
(Telegram) the skill stays loaded for as long as its tools are used. Without a space, the tools
offered are the ones there always were. Every name here is made up."""

from typing import Any

import pytest

from nexus.agent.graph import CORE_TOOLS, SKILL_TURNS, thread_id
from nexus.agent.service import AgentService
from nexus.agent.skills import SkillLibrary
from nexus.application import page_context
from nexus.application.users import get_user
from nexus.domain.ledger import UserId
from tests.fakes import ScriptedModel, call, say, scripted
from tests.integration.conftest import UowFactory
from tests.integration.test_space_tools import LOAD, agent, on, open_page, seed

pytestmark = pytest.mark.integration

SPACE_TOOLS = set(SkillLibrary.load(on=("spaces",)).tools()["spaces"])
GUIDANCE = SkillLibrary.load(on=("spaces",)).body("spaces")[:80]


async def skills_of(service: AgentService, user: UserId) -> dict[str, int]:
    config = {"configurable": {"thread_id": thread_id(user), "user_id": str(user)}}
    state = await service._graph.aget_state(config)  # type: ignore[arg-type]
    return dict(state.values.get("skills", {}))


def system_of(model: ScriptedModel, call_number: int) -> str:
    return str(model.seen[call_number][0].content)


async def test_the_space_tools_are_offered_on_a_space_page_with_the_skill_not_loaded(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    model = scripted(say("It is on the page."), say("ok"))
    service = agent(uow, model, scripted())
    page = open_page(mine)
    await service.handle_text(alice, "how am i doing?", "tg:1:1", page=page)
    assert model.bound[0] == (set(CORE_TOOLS) - {"present"}) | SPACE_TOOLS
    assert GUIDANCE in system_of(model, 0)  # the skill's instructions, as it was never loaded
    await service.handle_text(alice, "and now?", "tg:1:2")  # no page: the tools were not asked for
    assert model.bound[1] == set(CORE_TOOLS) - {"present"}
    assert GUIDANCE not in system_of(model, 1)


async def test_the_skills_instructions_are_not_repeated_when_it_is_loaded(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    model = scripted(LOAD, say("Loaded."))
    service = agent(uow, model, scripted())
    await service.handle_text(alice, "tick the venue", "tg:2:1", page=open_page(mine))
    assert await skills_of(service, alice) == {"spaces": SKILL_TURNS}
    assert GUIDANCE in str(model.seen[1][-1].content)  # the tool's answer to load_skill
    assert GUIDANCE not in system_of(model, 1)  # and not a second time in the prompt


async def test_after_many_messages_on_a_space_page_the_tools_are_still_there(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    mine = await seed(uow, alice)
    steps: list[Any] = [LOAD, say("Loaded.")]
    steps += [say(f"Reply {n}") for n in range(SKILL_TURNS + 3)]
    model = scripted(*steps)
    service = agent(uow, model, scripted())
    page = open_page(mine)
    await service.handle_text(alice, "who is coming?", "tg:3:0", page=page)
    for n in range(SKILL_TURNS + 3):
        await service.handle_text(alice, f"message {n}", f"tg:3:{n + 1}", page=page)
    assert await skills_of(service, alice) == {}  # the skill itself lapsed
    assert model.bound == [(set(CORE_TOOLS) - {"present"}) | SPACE_TOOLS]  # the page keeps them


async def test_a_skill_in_use_is_kept_loaded_where_there_is_no_page(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    turns = SKILL_TURNS + 3
    steps: list[Any] = [LOAD, call("list_spaces"), say("One space.")]
    for _ in range(turns):
        steps += [call("list_spaces"), say("Still one.")]
    model = scripted(*steps)
    service = agent(uow, model, scripted())
    await service.handle_text(alice, "what spaces do i have?", "tg:4:0")
    for n in range(turns):
        await service.handle_text(alice, f"and now {n}?", f"tg:4:{n + 1}")
    assert await skills_of(service, alice) == {"spaces": SKILL_TURNS}
    assert len(model.bound) == 2  # the core set, then with the space tools: never back


async def test_a_skill_not_used_still_lapses_where_there_is_no_page(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    await seed(uow, alice)
    model = scripted(LOAD, say("Loaded."), *[say("ok") for _ in range(SKILL_TURNS)])
    service = agent(uow, model, scripted())
    await service.handle_text(alice, "what spaces do i have?", "tg:5:0")
    for n in range(SKILL_TURNS):
        await service.handle_text(alice, f"note {n}", f"tg:5:{n + 1}")
    assert await skills_of(service, alice) == {}
    assert len(model.bound) == 2  # the core set, the space tools once loaded, the core set again


async def test_a_user_without_spaces_gets_no_space_tools_on_any_page(
    uow: UowFactory, alice: UserId
) -> None:
    mine = await seed(uow, alice)  # a space exists, the switch is off
    model = scripted(say("ok"))
    service = agent(uow, model, scripted())
    ref = page_context.PageRef(page_context.Kind.SPACE, str(mine.id))
    page = await page_context.resolve(uow, await get_user(uow(), alice), ref)
    assert page is None  # a space page is no page for them
    await service.handle_text(alice, "hello", "tg:6:1", page=page)
    assert model.bound == [set(CORE_TOOLS) - {"present"}]
