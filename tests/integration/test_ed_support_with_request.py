"""An eating-disorder disclosure that comes with a request: the support message still goes first,
and the request is still answered, under Health's rules. Made-up data."""

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.agent.ed_support import ahead
from nexus.agent.service import Button, Reply
from nexus.domain.ledger import UserId
from tests.fakes import call, say, scripted
from tests.integration.conftest import UowFactory
from tests.integration.test_agent import build, only

pytestmark = pytest.mark.integration

ASK = "Make me a space for eating better... i used to have an eating disorder"
SUPPORT = "Eating Disorders Programme"


async def test_the_support_message_comes_first_and_the_request_is_still_answered(
    uow: UowFactory, alice: UserId, engine: AsyncEngine
) -> None:
    from nexus.infra.db.tables import health_safety_events

    model = scripted(say("Happy to. A page for regular meals and cooking, no numbers on it."))
    reply = only(await build(uow, model).handle_text(alice, ASK, "tg:1:1"))
    assert reply.text.startswith("Thank you for telling me") and SUPPORT in reply.text
    assert reply.text.index(SUPPORT) < reply.text.index("Happy to")
    assert reply.text.count(SUPPORT) == 1
    assert len(model.seen) == 1
    shown = "\n".join(str(m.content) for m in model.seen[0])
    assert "eating-disorder support message" in shown and "no weight, calorie" in shown
    async with engine.connect() as connection:
        found = await connection.execute(select(health_safety_events.c.kind))
        assert list(found.scalars().all())  # the disclosure is still recorded


async def test_a_disclosure_with_no_request_is_still_the_support_message_alone(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted()  # any model call fails the test
    reply = only(await build(uow, model).handle_text(alice, "I've been purging after dinner", "x"))
    assert SUPPORT in reply.text and model.seen == []


async def test_the_support_message_is_not_repeated_by_a_reply_after_tool_calls(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted(call("list_spaces"), say("You have no pages yet. Want one for meals?"))
    reply = only(await build(uow, model).handle_text(alice, ASK, "tg:1:2"))
    assert reply.text.count(SUPPORT) == 1 and reply.text.startswith("Thank you for telling me")
    assert reply.text.endswith("Want one for meals?")


async def test_the_next_message_is_not_marked(uow: UowFactory, alice: UserId) -> None:
    model = scripted(say("Sure."), say("Done."))
    agent = build(uow, model)
    first = only(await agent.handle_text(alice, ASK, "tg:1:3"))
    second = only(await agent.handle_text(alice, "thanks, make it Mondays", "tg:1:4"))
    assert SUPPORT in first.text and SUPPORT not in second.text


async def test_wanting_to_be_sick_gets_the_support_message_and_no_model(
    uow: UowFactory, alice: UserId
) -> None:
    model = scripted()  # "make" is no request here
    reply = only(await build(uow, model).handle_text(alice, "I want to make myself throw up", "x"))
    assert SUPPORT in reply.text and model.seen == []


async def test_the_support_message_goes_out_when_the_turn_fails(
    uow: UowFactory, alice: UserId
) -> None:
    reply = only(await build(uow, scripted()).handle_text(alice, ASK, "tg:1:5"))  # no script
    assert reply.text.startswith("Thank you for telling me") and SUPPORT in reply.text


async def test_the_support_message_comes_before_a_question_to_confirm() -> None:
    replies = [Reply("Delete it all?", [[Button("Confirm", "hitl:x:y")]])]

    async def turn() -> list[Reply]:
        return replies

    first, card = await ahead(turn(), ASK)
    assert SUPPORT in first.text and not first.buttons
    assert card is replies[0]


async def test_the_support_message_goes_alone_when_the_turn_raises() -> None:
    async def turn() -> list[Reply]:
        raise RuntimeError("made up")

    assert only(await ahead(turn(), ASK)).text.startswith("Thank you for telling me")
