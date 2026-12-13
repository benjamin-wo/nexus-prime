"""Migration 0089: production went past 0078 before 0077 was slotted in beneath it, so it never
got ``health_safety_events`` and nothing could be erased."""

import pytest
from sqlalchemy import Connection, inspect, select, text
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.infra.db.engine import make_engine
from nexus.infra.db.tables import users
from nexus.infra.db.uow import SqlUnitOfWork

from .conftest import APP_ROLE, make_user, upgrade
from .test_schema import _diff

pytestmark = pytest.mark.integration

TABLE = "health_safety_events"


def _shape(c: Connection) -> dict[str, object]:
    """The table as the database has it: what the two migrations must agree on."""
    found = inspect(c)
    policies = c.execute(
        text("SELECT policyname, cmd, qual, with_check FROM pg_policies WHERE tablename = :table"),
        {"table": TABLE},
    )
    secured = c.execute(
        text("SELECT relrowsecurity FROM pg_class WHERE relname = :table"), {"table": TABLE}
    )
    return {
        "columns": [(x["name"], str(x["type"]), x["nullable"]) for x in found.get_columns(TABLE)],
        "indexes": found.get_indexes(TABLE),
        "foreign keys": found.get_foreign_keys(TABLE),
        "checks": found.get_check_constraints(TABLE),
        "primary key": found.get_pk_constraint(TABLE),
        "policies": [tuple(row) for row in policies],
        "row security": secured.scalar_one(),
    }


async def test_a_database_that_missed_0077_gets_the_table_and_can_erase(
    empty_database_url: str, admin_engine: AsyncEngine
) -> None:
    await upgrade(empty_database_url, "0088")
    async with admin_engine.begin() as c:
        as_0077_made_it = await c.run_sync(_shape)
        await c.execute(text(f"DROP TABLE {TABLE}"))  # as production was

    await upgrade(empty_database_url)
    async with admin_engine.begin() as c:
        assert await c.run_sync(_shape) == as_0077_made_it
        assert await c.run_sync(_diff) == []

    engine = make_engine(empty_database_url, app_role=APP_ROLE)
    try:

        def uow() -> SqlUnitOfWork:
            return SqlUnitOfWork(engine)

        alice = await make_user(uow, 1)
        bob = await make_user(uow, 2)
        async with uow() as tx:
            assert await tx.user_data.rows(alice, TABLE) == []  # the export reads it too
            await tx.user_data.erase(alice, chat_thread="t")
            await tx.commit()
        async with admin_engine.begin() as c:
            left: list[object] = list((await c.execute(select(users.c.id))).scalars())
        assert left == [bob]
    finally:
        await engine.dispose()


async def test_a_database_that_has_the_table_is_left_alone(
    empty_database_url: str, admin_engine: AsyncEngine
) -> None:
    """0089 does nothing there: the table is the same one, not dropped and made again."""
    same_table = text(f"SELECT '{TABLE}'::regclass::oid")
    await upgrade(empty_database_url, "0088")
    async with admin_engine.begin() as c:
        before: int = (await c.execute(same_table)).scalar_one()
    await upgrade(empty_database_url, "0089")
    async with admin_engine.begin() as c:
        assert (await c.execute(same_table)).scalar_one() == before
