"""The Settings row for space suggestions (ADR 0009, plan Phase 4.2), against a real Postgres
through the real app: the two switches, on and off, "Reset what I said no to", someone else's
rows left alone, and that the route is not taken for a space id. Every name here is made up."""

from uuid import uuid4

import pytest

from nexus.agent.space_suggestions import SHOW_SUGGESTIONS
from nexus.application import space_suggestions as cases
from nexus.application.users import get_user
from tests.integration.conftest import UowFactory
from tests.integration.test_spaces_api import NOW, OTHER, person, running
from tests.integration.test_web_api import MEMBER, OWNER, Browser

pytestmark = pytest.mark.integration

URL = "/api/spaces/suggestions"


def answer(enabled: bool, blocked: int) -> dict[str, object]:
    return {"enabled": enabled, "blocked": blocked, "shown": SHOW_SUGGESTIONS}


async def test_it_is_there_only_when_both_switches_are_on(
    empty_database_url: str, uow: UowFactory
) -> None:
    await person(uow, OWNER, spaces=False)
    await person(uow, MEMBER)
    async with running(empty_database_url, spaces=False) as (_, browser, _):
        assert (await browser.get(URL)).status_code == 404  # not even a 401
        await browser.login(MEMBER)
        assert (await browser.get(URL)).status_code == 404
        assert (await browser.send("PATCH", URL, {"enabled": False})).status_code == 404
        assert (await browser.send("DELETE", URL)).status_code == 404
    async with running(empty_database_url) as (app, browser, _):
        assert (await browser.get(URL)).status_code == 401
        owner = Browser(app, browser.clock)
        await owner.login(OWNER)
        assert (await owner.get(URL)).status_code == 404  # on globally, not for them
        await browser.login(MEMBER)
        assert (await browser.get(URL)).json() == answer(True, 0)


async def test_the_switch_and_the_reset(empty_database_url: str, uow: UowFactory) -> None:
    me = await person(uow, MEMBER)
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        off = await browser.send("PATCH", URL, {"enabled": False})
        assert off.json() == answer(False, 0)
        assert (await browser.get(URL)).json()["enabled"] is False
        await browser.send("PATCH", URL, {"enabled": False})  # again is the same
        user = await get_user(uow(), me)
        await cases.never_subject(uow(), me, "bake bread", now=NOW)
        await cases.not_now(uow(), me, "learn swim", now=NOW)
        assert (await browser.get(URL)).json() == answer(False, 2)
        reset = await browser.send("DELETE", URL)
        assert reset.json() == answer(False, 0)  # the switch stays as it was
        on = await browser.send("PATCH", URL, {"enabled": True})
        assert on.json() == answer(True, 0)
        assert (await cases.settings(uow, user, now=NOW)).enabled is True


async def test_one_users_settings_are_not_anothers(
    empty_database_url: str, uow: UowFactory
) -> None:
    mine = await person(uow, MEMBER)
    theirs = await person(uow, OTHER)
    await cases.never_subject(uow(), theirs, "bake bread", now=NOW)
    async with running(empty_database_url) as (app, browser, _):
        await browser.login(MEMBER)
        other = Browser(app, browser.clock)
        await other.login(OTHER)
        await browser.send("PATCH", URL, {"enabled": False})
        await browser.send("DELETE", URL)
        assert (await other.get(URL)).json() == answer(True, 1)
        assert (await browser.get(URL)).json() == answer(False, 0)
    assert mine != theirs


async def test_a_body_that_is_not_a_switch_is_refused(
    empty_database_url: str, uow: UowFactory
) -> None:
    await person(uow, MEMBER)
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        assert (await browser.send("PATCH", URL, {})).status_code == 422
        assert (await browser.send("PATCH", URL, {"enabled": True, "x": 1})).status_code == 422


async def test_a_space_id_still_reads_as_one(empty_database_url: str, uow: UowFactory) -> None:
    await person(uow, MEMBER)
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        assert (await browser.get(f"/api/spaces/{uuid4()}")).status_code == 404
        assert (await browser.get("/api/spaces")).json() == {"spaces": []}
