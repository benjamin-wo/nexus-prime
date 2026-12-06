"""A spoken turn (ADR 0002) gets a spoken-style block at the end of its prompt; a typed turn's
prompt is exactly what it was, so its cached prefix is untouched. All made-up."""

from datetime import UTC, datetime
from typing import Any, cast
from uuid import uuid4

import pytest

from nexus.agent import graph as graph_module
from nexus.agent.graph import ABOUT_THE_USER, SPOKEN_STYLE, AgentState
from nexus.agent.tools import ToolContext, UowFactory
from nexus.domain.ledger import Role, User, UserId
from nexus.domain.voice import Preset, reminder, settings_for
from tests.unit.test_prompt_cache import build

NOW = datetime(2026, 11, 17, 9, 30, tzinfo=UTC)
USER = User(
    UserId(uuid4()), 1, 1, "Asia/Singapore", "SGD", Role.MEMBER, datetime(2026, 1, 1, tzinfo=UTC)
)


@pytest.fixture(autouse=True)
def lists(monkeypatch: pytest.MonkeyPatch) -> None:
    async def categories(uow: object, user_id: UserId) -> list[Any]:
        return []

    async def rules(uow: object, user_id: UserId) -> list[Any]:
        return []

    monkeypatch.setattr(graph_module, "list_categories", categories)
    monkeypatch.setattr(graph_module, "list_rules", rules)


async def prompt(*, spoken: bool | None = None, **state: Any) -> str:
    ctx = ToolContext(user=USER, uow=cast(UowFactory, lambda: None), now=NOW)
    full = cast(AgentState, {"messages": [], "steps": 0, **state})
    graph = build()
    if spoken is None:  # as every caller did before spoken turns
        return await graph._prompt(ctx, full)
    return await graph._prompt(ctx, full, spoken=spoken)


async def test_only_a_spoken_turn_gets_the_spoken_style() -> None:
    assert SPOKEN_STYLE in await prompt(spoken=True)
    assert SPOKEN_STYLE not in await prompt(spoken=False)
    assert "spoken aloud" not in await prompt(spoken=False)


async def test_a_typed_turn_is_unchanged() -> None:
    typed = await prompt()  # built without the flag, as before spoken turns
    assert await prompt(spoken=False) == typed
    # The spoken block is the only difference: take it out and the prompts are equal.
    assert (await prompt(spoken=True)).replace(f"\n\n{SPOKEN_STYLE}", "") == typed


async def test_the_spoken_style_comes_after_the_cached_part() -> None:
    typed, spoken = await prompt(spoken=False), await prompt(spoken=True)
    # Everything a typed turn sends is the start of the spoken one: nothing moved.
    assert spoken.startswith(typed)
    assert spoken.index(SPOKEN_STYLE) > spoken.index(ABOUT_THE_USER)


async def test_the_voice_still_has_the_last_word() -> None:
    chill = settings_for(Preset.CHILL)
    end = reminder(chill)
    spoken = await prompt(spoken=True, voice_end=end)
    assert spoken.endswith(end)
    assert spoken.index(SPOKEN_STYLE) < spoken.index(end)


def test_the_spoken_style_says_what_it_must() -> None:
    for words in ("one or", "two short sentences", "no lists", "emoji", "tables", "markdown"):
        assert words in SPOKEN_STYLE
    assert "fourteen hundred" in SPOKEN_STYLE
    assert "never advise" in SPOKEN_STYLE
