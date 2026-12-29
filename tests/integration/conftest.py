import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator

import asyncpg
import pytest
from alembic import command
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application.users import RegisterUser, register_user
from nexus.domain.ledger import UserId
from nexus.infra.db.engine import make_engine
from nexus.infra.db.migrations import alembic_config
from nexus.infra.db.uow import SqlUnitOfWork

# The role the app runs as: migration 0056 makes it, and row-level security applies to it.
APP_ROLE = "nexus_app"

type UowFactory = Callable[[], SqlUnitOfWork]


_ready: dict[str, str] = {}  # the migrated database new ones are copied from, by server


def _admin(url: str) -> str:
    server = make_url(os.environ["TEST_DATABASE_URL"]).set(drivername="postgresql")
    assert server.host == make_url(url).host
    return server.render_as_string(hide_password=False)


async def _migrate(url: str, revision: str) -> None:
    config = alembic_config(url)
    config.attributes["configure_logger"] = False
    # env.py drives its own event loop, so run it off this one.
    await asyncio.to_thread(command.upgrade, config, revision)


async def _untouched(url: str) -> bool:
    """Whether the database is brand new (no table yet) and nobody else is connected to it."""
    conn = await asyncpg.connect(make_url(url).set(drivername="postgresql").render_as_string(False))
    try:
        return bool(
            await conn.fetchval(
                "SELECT NOT EXISTS (SELECT 1 FROM pg_tables WHERE schemaname = 'public') "
                "AND (SELECT count(*) = 1 FROM pg_stat_activity WHERE datname = current_database())"
            )
        )
    finally:
        await conn.close()


async def upgrade(url: str, revision: str = "head") -> None:
    """Migrate the database. A brand-new one going to head is a copy of one this run migrated
    already: the same schema, without running every migration again for each test."""
    if revision != "head" or not await _untouched(url):
        await _migrate(url, revision)
        return
    admin = _admin(url)
    if admin not in _ready:
        name = f"nexus_test_ready_{uuid.uuid4().hex[:12]}"
        conn = await asyncpg.connect(admin)
        try:
            await conn.execute(f'CREATE DATABASE "{name}"')
        finally:
            await conn.close()
        _ready[admin] = name
        await _migrate(make_url(url).set(database=name).render_as_string(False), "head")
    database = make_url(url).database
    conn = await asyncpg.connect(admin)
    try:
        await conn.execute(f'DROP DATABASE "{database}" WITH (FORCE)')
        await conn.execute(f'CREATE DATABASE "{database}" TEMPLATE "{_ready[admin]}"')
    finally:
        await conn.close()


@pytest.fixture(scope="session", autouse=True)
def _drop_ready() -> Iterator[None]:
    yield

    async def drop() -> None:
        for admin, name in _ready.items():
            conn = await asyncpg.connect(admin)
            try:
                await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
            finally:
                await conn.close()

    asyncio.run(drop())


@pytest.fixture
async def engine(empty_database_url: str) -> AsyncIterator[AsyncEngine]:
    await upgrade(empty_database_url)
    engine = make_engine(empty_database_url, app_role=APP_ROLE)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
async def admin_engine(empty_database_url: str) -> AsyncIterator[AsyncEngine]:
    """The login user's own connection, not switched to the app role: for a test that takes
    migrations back and forth (a downgrade through 0056 removes the role) or has to read past
    row-level security."""
    engine = make_engine(empty_database_url)
    try:
        yield engine
    finally:
        await engine.dispose()


@pytest.fixture
def uow(engine: AsyncEngine) -> UowFactory:
    return lambda: SqlUnitOfWork(engine)


async def make_user(uow: UowFactory, telegram_user_id: int, currency: str = "SGD") -> UserId:
    registration = await register_user(
        uow(), RegisterUser(telegram_user_id=telegram_user_id, home_currency=currency)
    )
    return registration.user.id


@pytest.fixture
async def alice(uow: UowFactory) -> UserId:
    return await make_user(uow, 1001)


@pytest.fixture
async def bob(uow: UowFactory) -> UserId:
    return await make_user(uow, 2002)
