"""Per-user feature switches against a real Postgres (ADR 0007, rule 2): the table and its
row-level security, the owner's seeded row at startup (and a row they turned off staying off),
``stage_enabled`` on ``GET /api/me``, and the Stage socket refusing a user without the switch.
Every name here is made up."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from nexus.application.acting import acting_as
from nexus.application.features import SEED, STAGE, feature_on, set_feature
from nexus.channels.web.security import COOKIE
from nexus.domain.ledger import UserId
from nexus.main import Overrides, create_app
from nexus.settings import Settings
from nexus.unreleased.stage import api as stage_api
from tests.fakes import FakeTelegram, models, scripted
from tests.integration.conftest import APP_ROLE, UowFactory, make_user
from tests.integration.test_web_api import MEMBER, ORIGIN, OWNER, TOKEN, Browser, Clock

pytestmark = pytest.mark.integration

NOW = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)


@asynccontextmanager
async def acting(engine: AsyncEngine, user: UserId | None) -> AsyncIterator[AsyncConnection]:
    """One transaction as the app role, naming ``user`` (or nobody), rolled back at the end."""
    async with engine.connect() as db:
        async with db.begin() as transaction:
            if user is not None:
                await db.execute(
                    text("SELECT set_config('app.user_id', :id, true)"), {"id": str(user)}
                )
            yield db
            await transaction.rollback()


# --- the table and row-level security --------------------------------------------------------


async def test_a_user_sees_and_writes_only_their_own_rows(
    engine: AsyncEngine, uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    await set_feature(uow(), alice, STAGE, True, set_by="owner", now=NOW)
    await set_feature(uow(), bob, STAGE, False, set_by="bob", now=NOW)
    async with acting(engine, alice) as db:
        seen = (await db.execute(text("SELECT user_id, enabled FROM user_features"))).all()
        assert [(r.user_id, r.enabled) for r in seen] == [(alice, True)]
        with pytest.raises(DBAPIError, match="row-level security"):
            await db.execute(
                text(
                    "INSERT INTO user_features (user_id, feature, enabled, set_by) "
                    "VALUES (:u, 'x', true, 'alice')"
                ),
                {"u": bob},
            )


async def test_set_feature_replaces_the_row_and_the_row_dies_with_the_user(
    uow: UowFactory, alice: UserId
) -> None:
    await set_feature(uow(), alice, STAGE, True, set_by="owner", now=NOW)
    await set_feature(uow(), alice, STAGE, False, set_by="alice", now=NOW)
    with acting_as(alice):
        assert await feature_on(uow(), True, alice, STAGE) is False
        await set_feature(uow(), alice, STAGE, True, set_by="alice", now=NOW)
        assert await feature_on(uow(), True, alice, STAGE) is True
        assert await feature_on(uow(), False, alice, STAGE) is False  # the kill switch
    async with uow() as work:
        await work.user_data.erase(alice, chat_thread="t")
        await work.commit()
        assert await work.features.get(alice, STAGE) is None


# --- the app: seeding, /api/me and the socket ----------------------------------------------


async def person(uow: UowFactory, telegram_id: int) -> UserId:
    """A user who can sign in to the web app."""
    user = await make_user(uow, telegram_id)
    async with uow() as work:
        await work.ledger.grant_web_access(user, NOW)
        await work.commit()
    return user


@asynccontextmanager
async def running(url: str, *, stage: bool = True) -> AsyncIterator[tuple[Any, Browser]]:
    clock = Clock()
    app = create_app(
        Settings(
            _env_file=None,
            database_url=url,
            db_app_role=APP_ROLE,
            telegram_bot_token=TOKEN,
            telegram_webhook_secret="hook",
            admin_telegram_chat_id=OWNER,
            telegram_allowed_user_ids=(MEMBER,),
            web_origin=ORIGIN,
            default_timezone="UTC",
            stage_demo_enabled=stage,
        ),
        Overrides(
            models=models(scripted()),
            telegram=cast(Any, FakeTelegram()),
            checkpointer=InMemorySaver(),
            clock=lambda: clock.now,
        ),
    )
    async with app.router.lifespan_context(app):
        yield app, Browser(app, clock)


async def stage_rows(url: str) -> list[tuple[int, bool, str]]:
    from nexus.infra.db.engine import make_engine

    engine = make_engine(url)  # the login user, past row-level security
    try:
        async with engine.connect() as db:
            out = await db.execute(
                text(
                    "SELECT u.telegram_user_id, f.enabled, f.set_by FROM user_features f "
                    "JOIN users u ON u.id = f.user_id ORDER BY u.telegram_user_id"
                )
            )
            return [(r[0], r[1], r[2]) for r in out]
    finally:
        await engine.dispose()


async def test_the_owner_is_seeded_on_at_startup_and_a_row_they_turned_off_stays_off(
    empty_database_url: str, engine: AsyncEngine, uow: UowFactory
) -> None:
    owner = await person(uow, OWNER)
    await person(uow, MEMBER)
    async with running(empty_database_url):
        assert await stage_rows(empty_database_url) == [(OWNER, True, SEED)]
    async with running(empty_database_url):  # a second start changes nothing
        assert await stage_rows(empty_database_url) == [(OWNER, True, SEED)]
    await set_feature(uow(), owner, STAGE, False, set_by="owner", now=NOW)
    async with running(empty_database_url):
        assert await stage_rows(empty_database_url) == [(OWNER, False, "owner")]


async def test_nothing_is_seeded_without_the_flag_or_without_an_owner_user(
    empty_database_url: str, uow: UowFactory
) -> None:
    async with running(empty_database_url):  # the owner has not signed up yet: no error
        assert await stage_rows(empty_database_url) == []
    await person(uow, OWNER)
    async with running(empty_database_url, stage=False):
        assert await stage_rows(empty_database_url) == []


async def test_me_says_stage_enabled_for_the_owner_and_not_for_anyone_else(
    empty_database_url: str, uow: UowFactory
) -> None:
    await person(uow, OWNER)
    await person(uow, MEMBER)
    async with running(empty_database_url) as (app, owner):
        assert (await owner.login(OWNER)).json()["stage_enabled"] is True
        assert (await owner.get("/api/me")).json()["stage_enabled"] is True
        member = Browser(app, owner.clock)
        assert (await member.login(MEMBER)).json()["stage_enabled"] is False
        assert (await member.get("/api/me")).json()["stage_enabled"] is False
        # Not on the config, which is served before anyone signs in.
        assert (await member.get("/api/config")).json().get("stage_enabled") is None
    async with running(empty_database_url, stage=False) as (app, owner):  # the kill switch
        assert (await owner.login(OWNER)).json()["stage_enabled"] is False
        assert (await owner.get("/api/me")).json()["stage_enabled"] is False


class Socket:
    """Just enough of a WebSocket for the Stage endpoint's door: it closes before accepting."""

    class Accepted(Exception):
        pass

    def __init__(self, app: Any, browser: Browser) -> None:
        self.app = app
        self.headers = {"origin": ORIGIN}
        self.cookies = {COOKIE: browser.client.cookies[COOKIE]}
        self.closed: int | None = None

    async def close(self, code: int = 1000) -> None:
        self.closed = code

    async def accept(self) -> None:
        raise Socket.Accepted


async def knock(app: Any, browser: Browser) -> int | None:
    """The close code the Stage socket answers with, or None if it let the user in."""
    socket = Socket(app, browser)
    try:
        await stage_api.stage_socket(cast(Any, socket))
    except Socket.Accepted:
        return None
    return socket.closed


async def test_the_stage_socket_refuses_a_signed_in_user_without_the_switch(
    empty_database_url: str, uow: UowFactory
) -> None:
    await person(uow, OWNER)
    member_id = await person(uow, MEMBER)
    async with running(empty_database_url) as (app, owner):
        member = Browser(app, owner.clock)
        await owner.login(OWNER)
        await member.login(MEMBER)
        assert await knock(app, owner) is None
        assert await knock(app, member) == stage_api.CLOSE_OFF
        await set_feature(app.state.web.uow(), member_id, STAGE, True, set_by="owner", now=NOW)
        assert await knock(app, member) is None
        await set_feature(app.state.web.uow(), member_id, STAGE, False, set_by="member", now=NOW)
        assert await knock(app, member) == stage_api.CLOSE_OFF


async def test_the_stage_routes_are_404_for_a_user_without_the_switch(
    empty_database_url: str, uow: UowFactory
) -> None:
    await person(uow, OWNER)
    await person(uow, MEMBER)
    async with running(empty_database_url) as (app, owner):
        member = Browser(app, owner.clock)
        await owner.login(OWNER)
        await member.login(MEMBER)
        assert (await owner.get("/api/unreleased/stage/recent")).status_code == 200
        assert (await member.get("/api/unreleased/stage/recent")).status_code == 404
