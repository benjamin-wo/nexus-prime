"""An expense of 0 and a call that keeps failing: a meal said in passing once looped ``log_expense``
with an amount of 0 until the turn ran out of steps. Made-up data."""

from uuid import uuid4

import pytest

from nexus.agent.tools import ToolContext, build_tools, run_tool
from nexus.agent.tools.registry import REPEATED
from nexus.application.users import get_user
from nexus.domain.ledger import UserId
from tests.fakes import NOW, scripted
from tests.integration.conftest import UowFactory

pytestmark = pytest.mark.integration


async def ctx_for(uow: UowFactory, user: UserId, *, batch: bool = True) -> ToolContext:
    return ToolContext(await get_user(uow(), user), uow, NOW, batch=uuid4() if batch else None)


async def test_an_amount_of_zero_ends_the_retry_with_a_clear_result(
    uow: UowFactory, alice: UserId
) -> None:
    spec = build_tools(lambda _: "", scripted())["log_expense"]
    result = await run_tool(spec, await ctx_for(uow, alice), {"amount": "0", "merchant": "eggs"})
    assert result.text.startswith("Error: an amount of 0 is not an expense")
    assert "nothing was logged" in result.text
    assert "log_food" in result.text  # a meal is not an expense: where it goes instead
    assert "however often" in result.text  # and sending it again will not help


async def test_the_same_failing_call_is_not_run_twice_in_a_turn(
    uow: UowFactory, alice: UserId
) -> None:
    spec = build_tools(lambda _: "", scripted())["log_expense"]
    ctx = await ctx_for(uow, alice)
    args = {"amount": "0", "merchant": "placeholder"}
    first = await run_tool(spec, ctx, args)
    again = await run_tool(spec, ctx, args)
    assert first.text.startswith("Error: an amount of 0")
    assert again.text == REPEATED.format(why=first.text.removeprefix("Error: "))
    assert again.error == "Repeated" and not again.wrote
    # Other arguments are another call, and so is the same call in another turn.
    other = await run_tool(spec, ctx, {"amount": "0", "merchant": "eggs"})
    assert other.text.startswith("Error: an amount of 0")
    fresh = await run_tool(spec, await ctx_for(uow, alice), args)
    assert fresh.text.startswith("Error: an amount of 0")


async def test_a_change_made_since_lets_an_earlier_failure_be_tried_again(
    uow: UowFactory, alice: UserId
) -> None:
    tools = build_tools(lambda _: "", scripted())
    ctx = await ctx_for(uow, alice)
    bad = {"amount": "0"}
    assert (await run_tool(tools["log_expense"], ctx, bad)).text.startswith("Error:")
    done = await run_tool(tools["log_expense"], ctx, {"amount": "4.50", "merchant": "kopi"})
    assert done.wrote
    again = await run_tool(tools["log_expense"], ctx, bad)
    assert again.text.startswith("Error: an amount of 0")  # run again, not answered from memory


async def test_a_call_outside_a_turn_is_never_remembered(uow: UowFactory, alice: UserId) -> None:
    spec = build_tools(lambda _: "", scripted())["log_expense"]
    ctx = await ctx_for(uow, alice, batch=False)
    for _ in range(2):
        result = await run_tool(spec, ctx, {"amount": "0"})
        assert result.text.startswith("Error: an amount of 0")
