"""A tap on a space's Create or Not now button is part of the conversation the model reads: the
message after it knows the space was made (its name and id) and does not offer to make it again
once the user taps. Every name here is made up."""

import pytest

from nexus.agent.service import AgentService
from nexus.domain.ledger import UserId
from tests.fakes import ScriptedModel, call, say, scripted
from tests.integration.conftest import UowFactory
from tests.integration.test_space_tools import (
    LOAD,
    READING,
    agent,
    composed,
    on,
    only,
    spaces_of,
    tapped,
)

pytestmark = pytest.mark.integration


async def preview(
    uow: UowFactory, alice: UserId, model: ScriptedModel
) -> tuple[AgentService, str, str]:
    """A chat with a preview shown: the service, and the data of its two buttons."""
    service = agent(uow, model, scripted(composed()))
    reply = only(await service.handle_text(alice, READING, "tg:1:1"))
    return service, tapped(reply, "Create"), tapped(reply, "Not now")


def thread_text(model: ScriptedModel) -> str:
    return "\n".join(str(m.content) for m in model.seen[-1])


async def test_the_message_after_create_knows_the_space_was_made(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    model = scripted(
        LOAD,
        call("make_space", request=READING, asked=True),
        say("Here is the preview. Tap Create."),
        say("Added it."),
    )
    service, create, _ = await preview(uow, alice, model)
    await service.press(alice, create)
    (row,) = await spaces_of(uow, alice)
    await service.handle_text(alice, "add a book to it", "tg:1:2")
    seen = thread_text(model)
    assert "Made “Reading”" in seen and str(row.space.id) in seen
    assert seen.index("Here is the preview") < seen.index("Made “Reading”")
    assert seen.index("Made “Reading”") < seen.index("add a book to it")


async def test_the_message_after_not_now_knows_nothing_was_made(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    model = scripted(
        LOAD,
        call("make_space", request=READING, asked=True),
        say("Here is the preview. Tap Create."),
        say("Fine."),
    )
    service, _, no = await preview(uow, alice, model)
    await service.press(alice, no)
    await service.handle_text(alice, "ok, what else?", "tg:1:2")
    assert "OK, nothing was made." in thread_text(model)
    assert await spaces_of(uow, alice) == []


async def test_a_tap_that_did_nothing_is_not_added_to_the_conversation(
    uow: UowFactory, alice: UserId
) -> None:
    await on(uow, alice)
    model = scripted(say("hi"), say("hello"))
    service = agent(uow, model, scripted())
    await service.handle_text(alice, "hello", "tg:1:1")
    await service.press(alice, "space:new:nope")  # a preview that is gone
    await service.handle_text(alice, "again", "tg:1:2")
    assert "expired" not in thread_text(model)
