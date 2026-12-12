"""The Stage demo's storage and broadcast against a real Postgres: one user never reaches
another's screens (row-level security underneath, the user filter on top), only one screen is
active at a time, Delete my data takes the rows, and a published message crosses connections
through LISTEN/NOTIFY, as a pointer when it is too big for a notification. Every name here is
made up."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.domain.ledger import UserId
from nexus.infra.db.stage_tables import stage_events
from nexus.main import create_app
from nexus.settings import Settings
from nexus.unreleased.stage.broadcaster import INLINE_LIMIT, PostgresBroadcaster, channel
from nexus.unreleased.stage.repository import PgStageStore
from nexus.unreleased.stage.schemas import (
    PatchMsg,
    PushMsg,
    ServerMessage,
    StageScreen,
    VoiceAnchor,
)
from tests.integration.conftest import APP_ROLE, UowFactory

pytestmark = pytest.mark.integration

WHEN = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


def screen(
    screen_id: str, title: str = "Kyoto", *, pinned: bool = False, pad: int = 0
) -> StageScreen:
    return StageScreen(
        screen_id=screen_id,
        template="visual_moodboard",
        title=title,
        glasses_chip="Kyoto areas",
        crumb="Moodboard",
        anchors=[VoiceAnchor(ref="#1", entity_type="area", entity_id="a1", label="Higashiyama")],
        payload={"layout": "2x2", "items": [], "note": "x" * pad},
        pinned=pinned,
        created_at=WHEN,
    )


@pytest.fixture
def store(engine: AsyncEngine) -> PgStageStore:
    return PgStageStore(engine)


# --- storage ----------------------------------------------------------------------------


async def test_a_saved_screen_comes_back_whole(store: PgStageStore, alice: UserId) -> None:
    await store.save(alice, screen("s1"))
    assert await store.get(alice, "s1") == screen("s1")
    assert await store.active(alice) == screen("s1")
    [summary] = await store.recent(alice)
    assert (summary.screen_id, summary.crumb, summary.pinned) == ("s1", "Moodboard", False)


async def test_only_one_screen_is_active_and_saving_moves_it(
    store: PgStageStore, alice: UserId, admin_engine: AsyncEngine
) -> None:
    await store.save(alice, screen("s1"))
    await store.save(alice, screen("s2"))
    active = await store.active(alice)
    assert active is not None and active.screen_id == "s2"
    await store.save(alice, screen("s1", "Kyoto again"))  # back to the first
    active = await store.active(alice)
    assert active is not None and (active.screen_id, active.title) == ("s1", "Kyoto again")
    await store.save(alice, screen("s2", "Not active"), active=False)
    active = await store.active(alice)
    assert active is not None and active.screen_id == "s1"
    async with admin_engine.connect() as db:
        rows = await db.execute(
            text("SELECT is_active FROM stage_screens WHERE user_id = :u"), {"u": alice}
        )
        flags = [r.is_active for r in rows]
    assert sorted(flags) == [False, True]


async def test_the_database_itself_refuses_two_active_screens(
    store: PgStageStore, alice: UserId, admin_engine: AsyncEngine
) -> None:
    await store.save(alice, screen("s1"))
    await store.save(alice, screen("s2"), active=False)
    with pytest.raises(IntegrityError):
        async with admin_engine.begin() as db:
            await db.execute(
                text("UPDATE stage_screens SET is_active = true WHERE id = 's2' AND user_id = :u"),
                {"u": alice},
            )


async def test_recent_is_pinned_first_then_newest_and_limited(
    store: PgStageStore, alice: UserId
) -> None:
    for name in ("s1", "s2", "s3", "s4"):
        await store.save(alice, screen(name))
    assert await store.set_pinned(alice, "s2", True)
    assert [s.screen_id for s in await store.recent(alice)] == ["s2", "s4", "s3", "s1"]
    assert [s.screen_id for s in await store.recent(alice, limit=2)] == ["s2", "s4"]
    await store.save(alice, screen("s1", pinned=False))
    assert [s.screen_id for s in await store.recent(alice)][:2] == ["s2", "s1"]
    assert await store.set_pinned(alice, "s2", False)
    assert [s.screen_id for s in await store.recent(alice)] == ["s1", "s4", "s3", "s2"]
    assert await store.set_pinned(alice, "nope", True) is False


async def test_dismissing_ends_active_but_keeps_the_screen(
    store: PgStageStore, alice: UserId
) -> None:
    await store.save(alice, screen("s1"))
    await store.dismiss(alice, "s1")
    assert await store.active(alice) is None
    assert [s.screen_id for s in await store.recent(alice)] == ["s1"]


async def test_events_are_stored_and_go_with_their_screen(
    store: PgStageStore, alice: UserId, admin_engine: AsyncEngine
) -> None:
    await store.save(alice, screen("s1"))
    await store.log_event(alice, "s1", "glanced", 1500)
    await store.log_event(alice, "s1", "dismissed", None)
    await store.log_event(alice, "gone", "glanced", 10)  # no such screen: dropped quietly
    async with admin_engine.begin() as db:
        rows = (
            await db.execute(
                select(stage_events.c.event, stage_events.c.dwell_ms).order_by(stage_events.c.id)
            )
        ).all()
        assert [tuple(r) for r in rows] == [("glanced", 1500), ("dismissed", None)]
        await db.execute(text("DELETE FROM stage_screens WHERE id = 's1'"))
        assert (await db.execute(text("SELECT count(*) FROM stage_events"))).scalar_one() == 0


# --- isolation --------------------------------------------------------------------------


async def test_one_user_cannot_read_pin_or_see_anothers_screens(
    store: PgStageStore, alice: UserId, bob: UserId
) -> None:
    await store.save(alice, screen("a1", "Alice's"))
    await store.save(bob, screen("b1", "Bob's"))
    assert await store.get(alice, "b1") is None
    assert await store.get(bob, "a1") is None
    assert [s.screen_id for s in await store.recent(alice)] == ["a1"]
    assert [s.screen_id for s in await store.recent(bob)] == ["b1"]
    assert await store.set_pinned(alice, "b1", True) is False
    assert await store.set_pinned(bob, "a1", True) is False
    await store.dismiss(alice, "b1")
    await store.log_event(alice, "b1", "glanced", 5)
    bobs = await store.get(bob, "b1")
    assert bobs is not None and bobs.pinned is False
    active = await store.active(bob)
    assert active is not None and active.screen_id == "b1"  # still active
    # The same screen id for two users is two screens.
    await store.save(bob, screen("a1", "Bob's own a1"))
    mine = await store.get(alice, "a1")
    assert mine is not None and mine.title == "Alice's"


async def test_row_security_holds_even_without_the_users_filter(
    store: PgStageStore, engine: AsyncEngine, alice: UserId, bob: UserId
) -> None:
    await store.save(alice, screen("a1"))
    await store.save(bob, screen("b1"))
    await store.log_event(bob, "b1", "opened", None)
    async with engine.connect() as db:
        async with db.begin():
            await db.execute(text("SELECT set_config('app.user_id', :u, true)"), {"u": str(alice)})
            seen = (await db.execute(text("SELECT id, user_id FROM stage_screens"))).all()
            assert [(r.id, r.user_id) for r in seen] == [("a1", alice)]
            events: int = (await db.execute(text("SELECT count(*) FROM stage_events"))).scalar_one()
            assert events == 0
            with pytest.raises(DBAPIError):  # cannot write a row as someone else
                await db.execute(
                    text(
                        "INSERT INTO stage_screens (id, user_id, template, title, glasses_chip, "
                        "crumb, payload) VALUES ('x', :u, 't', 't', 'c', 'c', '{}')"
                    ),
                    {"u": bob},
                )


# --- delete my data ---------------------------------------------------------------------


async def test_delete_my_data_removes_the_stage_rows_and_only_mine(
    store: PgStageStore, uow: UowFactory, admin_engine: AsyncEngine, alice: UserId, bob: UserId
) -> None:
    for who in (alice, bob):
        await store.save(who, screen("s1"))
        await store.log_event(who, "s1", "opened", 200)
    async with uow() as tx:
        await tx.user_data.erase(alice, chat_thread="thread-alice")
        await tx.commit()
    async with admin_engine.connect() as db:
        for table in ("stage_screens", "stage_events"):
            rows = await db.execute(text(f"SELECT user_id FROM {table}"))  # noqa: S608
            owners = [r.user_id for r in rows]
            assert owners == [bob]


# --- broadcast --------------------------------------------------------------------------


class Inbox:
    def __init__(self) -> None:
        self.messages: list[ServerMessage] = []
        self._got = asyncio.Event()

    async def __call__(self, message: ServerMessage) -> None:
        self.messages.append(message)
        self._got.set()

    async def next(self) -> ServerMessage:
        await asyncio.wait_for(self._got.wait(), timeout=10)
        self._got.clear()
        return self.messages[-1]

    async def quiet(self) -> bool:
        """Whether nothing arrives in the next moment."""
        try:
            await asyncio.wait_for(self._got.wait(), timeout=0.5)
        except TimeoutError:
            return True
        return False


@pytest.fixture
async def broadcaster(
    engine: AsyncEngine, store: PgStageStore
) -> AsyncIterator[PostgresBroadcaster]:
    broadcaster = PostgresBroadcaster(engine, store)
    await broadcaster.start()
    try:
        yield broadcaster
    finally:
        await broadcaster.stop()


async def test_a_published_message_reaches_the_users_subscribers_only(
    broadcaster: PostgresBroadcaster, alice: UserId, bob: UserId
) -> None:
    first, second, theirs = Inbox(), Inbox(), Inbox()
    await broadcaster.subscribe(alice, first)
    leave = await broadcaster.subscribe(alice, second)
    await broadcaster.subscribe(bob, theirs)
    pushed = PushMsg(screen=screen("s1"))
    await broadcaster.publish(alice, pushed)
    assert await first.next() == pushed
    assert await second.next() == pushed
    assert await theirs.quiet()
    await leave()
    await broadcaster.publish(alice, pushed)
    assert await first.next() == pushed
    assert await second.quiet()


async def test_the_channel_is_dropped_when_the_last_socket_leaves(
    broadcaster: PostgresBroadcaster, alice: UserId
) -> None:
    inbox = Inbox()
    leave = await broadcaster.subscribe(alice, inbox)
    assert channel(alice) == f"stage_{alice.hex}"
    assert channel(alice) in broadcaster._channels
    await leave()
    assert channel(alice) not in broadcaster._channels
    await broadcaster.publish(alice, PushMsg(screen=screen("s1")))
    assert await inbox.quiet()
    again = await broadcaster.subscribe(alice, inbox)  # and comes back with the next one
    await broadcaster.publish(alice, PushMsg(screen=screen("s1")))
    await inbox.next()
    await again()


async def test_a_big_screen_travels_as_a_pointer_and_keeps_its_kind(
    broadcaster: PostgresBroadcaster, store: PgStageStore, alice: UserId, bob: UserId
) -> None:
    big = screen("big", "Big one", pad=20_000)
    patch = PatchMsg(screen=big, changed_refs=["#1"], undoable=True)
    assert len(patch.model_dump_json()) > INLINE_LIMIT  # more than a notification can carry
    inbox = Inbox()
    await broadcaster.subscribe(alice, inbox)
    await store.save(alice, big)
    await broadcaster.publish(alice, patch)
    got = await inbox.next()
    # Re-read from the store, still a patch: the highlights and the undo chip survive.
    assert got == PatchMsg(screen=big, changed_refs=["#1"], undoable=True)
    await broadcaster.publish(alice, PushMsg(screen=big))
    assert await inbox.next() == PushMsg(screen=big)

    small = PatchMsg(screen=screen("small"), changed_refs=["#1"])
    await store.save(alice, small.screen)
    await broadcaster.publish(alice, small)
    assert await inbox.next() == small  # small enough: the message itself

    # A pointer is read as the receiving user: another user's screen id finds nothing.
    await store.save(bob, screen("big", "Bob's big one", pad=20_000))
    await broadcaster.publish(alice, PatchMsg(screen=screen("big", pad=20_000)))
    got = await inbox.next()
    assert isinstance(got, PatchMsg) and got.screen.title == "Big one"


async def test_a_pointer_to_a_screen_that_is_gone_is_dropped(
    broadcaster: PostgresBroadcaster, alice: UserId
) -> None:
    inbox = Inbox()
    await broadcaster.subscribe(alice, inbox)
    await broadcaster.publish(alice, PushMsg(screen=screen("never-saved", pad=20_000)))
    assert await inbox.quiet()


async def test_two_processes_share_messages(
    engine: AsyncEngine, store: PgStageStore, alice: UserId
) -> None:
    """Two broadcasters on one database stand in for two processes."""
    one, two = PostgresBroadcaster(engine, store), PostgresBroadcaster(engine, store)
    await one.start()
    await two.start()
    try:
        inbox = Inbox()
        await two.subscribe(alice, inbox)
        pushed = PushMsg(screen=screen("s1", WHEN.isoformat() + str(timedelta())))
        await one.publish(alice, pushed)
        assert await inbox.next() == pushed
    finally:
        await one.stop()
        await two.stop()


# --- wiring -----------------------------------------------------------------------------


@pytest.mark.parametrize("enabled", [False, True])
async def test_the_app_makes_and_starts_the_stage_only_when_the_flag_is_on(
    engine: AsyncEngine, empty_database_url: str, enabled: bool
) -> None:
    app = create_app(
        Settings(
            _env_file=None,
            database_url=empty_database_url,
            db_app_role=APP_ROLE,
            stage_demo_enabled=enabled,
        )
    )
    async with app.router.lifespan_context(app):
        assert hasattr(app.state, "stage_store") is enabled
        assert hasattr(app.state, "stage_broadcaster") is enabled
        if enabled:
            assert isinstance(app.state.stage_store, PgStageStore)
            broadcaster = app.state.stage_broadcaster
            assert isinstance(broadcaster, PostgresBroadcaster)
            assert broadcaster._connection is not None  # listening
    if enabled:
        assert broadcaster._connection is None  # and stopped with the app
