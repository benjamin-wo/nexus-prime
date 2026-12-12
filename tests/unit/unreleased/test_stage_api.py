"""The Stage socket and its HTTP routes, on a small app with a fake signed-in session, the
in-memory store and broadcaster. Every name is made up."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from nexus.channels.web.security import COOKIE, WebRuntime
from nexus.domain.access import Session, token_hash
from nexus.domain.ledger import Role, User, UserId
from nexus.settings import Settings
from nexus.unreleased.stage import api
from nexus.unreleased.stage.broadcaster import InMemoryBroadcaster
from nexus.unreleased.stage.ports import Emit, StageController, StageStore
from nexus.unreleased.stage.repository import InMemoryStageStore
from nexus.unreleased.stage.schemas import (
    ClientMessage,
    PushMsg,
    StageScreen,
    TextTurnMsg,
    TranscriptMsg,
)

ORIGIN = "https://nexus.test"
NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)
DB = "postgresql://u:p@h/db"
WS = "/api/unreleased/stage/ws"
CSRF = "csrf-token"
ANN_TOKEN, BEN_TOKEN, GUEST_TOKEN = "ann-token", "ben-token", "guest-token"


def person(role: Role = Role.MEMBER, *, demo: bool = False) -> User:
    return User(
        id=UserId(uuid4()),
        telegram_user_id=-5 if demo else 5,
        telegram_chat_id=None,
        timezone="UTC",
        home_currency="SGD",
        role=role,
        created_at=NOW,
        web_access_granted_at=NOW,
        demo_expires_at=NOW + timedelta(days=1) if demo else None,
    )


class FakeLedger:
    def __init__(self, sessions: dict[str, Session], users: dict[UserId, User]) -> None:
        self._sessions, self._users = sessions, users

    async def get_session(self, hash_: str) -> Session | None:
        return self._sessions.get(hash_)

    async def get_user(self, user_id: UserId, *, for_update: bool = False) -> User | None:
        return self._users.get(user_id)


class FakeFeatures:
    """``user_features`` in a dict: (user, feature) to on or off."""

    def __init__(self) -> None:
        self.rows: dict[tuple[UserId, str], bool] = {}

    async def get(self, user_id: UserId, feature: str) -> bool | None:
        return self.rows.get((user_id, feature))


class FakeUow:
    def __init__(self, ledger: FakeLedger, features: FakeFeatures) -> None:
        self.ledger = ledger
        self.features = features

    async def __aenter__(self) -> "FakeUow":
        return self

    async def __aexit__(self, *_: object) -> None:
        return None


class World:
    def __init__(self, *, enabled: bool = True) -> None:
        self.ann, self.ben = person(), person()
        self.guest = person(Role.GUEST)
        self.demo = person(demo=True)
        who = {ANN_TOKEN: self.ann, BEN_TOKEN: self.ben, GUEST_TOKEN: self.guest}
        sessions = {
            token_hash(t): Session(token_hash(t), u.id, CSRF, NOW, NOW + timedelta(days=30))
            for t, u in who.items()
        }
        ledger = FakeLedger(sessions, {u.id: u for u in who.values()})
        # The Stage is switched on for these people; guests never get that far.
        self.features = FakeFeatures()
        for user in (self.ann, self.ben, self.demo):
            self.features.rows[(user.id, "stage")] = True
        self.store = InMemoryStageStore()
        self.broadcaster = InMemoryBroadcaster()
        self.app = FastAPI()
        self.app.include_router(api.router)
        settings = Settings(_env_file=None, database_url=DB, stage_demo_enabled=enabled)
        self.app.state.settings = settings
        self.app.state.web = WebRuntime(
            settings=settings,
            origin=ORIGIN,
            uow=lambda: cast(Any, FakeUow(ledger, self.features)),
            service=cast(Any, None),
            clock=lambda: NOW,
            bot_username=cast(Any, None),
            rates=cast(Any, None),
        )
        self.app.state.stage_store = self.store
        self.app.state.stage_broadcaster = self.broadcaster

    def client(self, token: str | None = ANN_TOKEN) -> TestClient:
        client = TestClient(self.app, base_url=ORIGIN)
        if token:
            client.cookies.set(COOKIE, token)
        return client


def screen(screen_id: str = "s1", title: str = "Kyoto") -> StageScreen:
    return StageScreen(
        screen_id=screen_id,
        template="visual_moodboard",
        title=title,
        glasses_chip="Kyoto areas",
        crumb="Moodboard",
        anchors=[],
        payload={"layout": "2x2", "items": []},
        created_at=NOW,
    )


def refused(client: TestClient, **headers: str) -> int:
    with pytest.raises(WebSocketDisconnect) as gone:
        with client.websocket_connect(WS, headers={"origin": ORIGIN, **headers}):
            pass
    return gone.value.code


# --- the socket's door ------------------------------------------------------------------


def test_off_by_default_the_socket_closes_4404() -> None:
    assert refused(World(enabled=False).client()) == 4404


def test_the_flag_is_off_in_settings_unless_set() -> None:
    assert Settings(_env_file=None, database_url=DB).stage_demo_enabled is False


def test_without_a_session_the_socket_closes_4401() -> None:
    world = World()
    assert refused(world.client(None)) == 4401
    assert refused(world.client("not-a-session")) == 4401


def test_a_signed_in_user_without_the_feature_closes_4404() -> None:
    world = World()
    del world.features.rows[(world.ann.id, "stage")]  # no row at all
    assert refused(world.client()) == 4404
    world.features.rows[(world.ann.id, "stage")] = False  # a row turned off
    assert refused(world.client()) == 4404
    # Someone else's switch does not help, and theirs still works.
    with world.client(BEN_TOKEN).websocket_connect(WS, headers={"origin": ORIGIN}) as ws:
        assert ws.receive_json()["type"] == "stage.sync"


def test_the_sign_in_check_comes_before_the_feature_check() -> None:
    world = World()
    assert refused(world.client(None)) == 4401  # 4401, not 4404, for a stranger


def test_the_global_flag_is_the_kill_switch_whatever_the_rows_say() -> None:
    world = World(enabled=False)  # every row is on
    assert refused(world.client()) == 4404
    assert refused(world.client(BEN_TOKEN)) == 4404


def test_the_http_routes_are_404_for_a_user_without_the_feature() -> None:
    world = World()
    world.features.rows[(world.ben.id, "stage")] = False
    assert world.client(ANN_TOKEN).get("/api/unreleased/stage/recent").status_code == 200
    assert world.client(BEN_TOKEN).get("/api/unreleased/stage/recent").status_code == 404
    assert world.client(None).get("/api/unreleased/stage/recent").status_code == 401


def test_a_guest_is_refused_like_everywhere_else() -> None:
    assert refused(World().client(GUEST_TOKEN)) == 4401


def test_another_origin_is_refused() -> None:
    world = World()
    assert refused(world.client(), origin="https://evil.test") == 4403
    with pytest.raises(WebSocketDisconnect) as gone:
        with world.client().websocket_connect(WS):  # no Origin at all
            pass
    assert gone.value.code == 4403


# --- one connection ---------------------------------------------------------------------


async def test_connecting_sends_the_sync_with_the_active_screen_and_recent() -> None:
    world = World()
    await world.store.save(world.ann.id, screen("s1"), active=False)
    await world.store.save(world.ann.id, screen("s2", "Active one"))
    await world.store.save(world.ben.id, screen("b1", "Not yours"))
    with world.client().websocket_connect(WS, headers={"origin": ORIGIN}) as ws:
        sync = ws.receive_json()
    assert sync["type"] == "stage.sync"
    assert sync["active"]["screen_id"] == "s2"
    assert [s["screen_id"] for s in sync["recent"]] == ["s2", "s1"]


def test_a_new_user_gets_an_empty_sync() -> None:
    world = World()
    with world.client().websocket_connect(WS, headers={"origin": ORIGIN}) as ws:
        assert ws.receive_json() == {"type": "stage.sync", "active": None, "recent": []}


def test_a_demo_account_is_let_in() -> None:
    world = World()
    # Sessions are looked up by token: add one for the demo user.
    ledger = world.app.state.web.uow().ledger
    ledger._users[world.demo.id] = world.demo
    ledger._sessions[token_hash("demo")] = Session(
        token_hash("demo"), world.demo.id, CSRF, NOW, NOW + timedelta(hours=24)
    )
    with world.client("demo").websocket_connect(WS, headers={"origin": ORIGIN}) as ws:
        assert ws.receive_json()["type"] == "stage.sync"


def test_a_typed_turn_is_echoed_as_a_transcript() -> None:
    world = World()
    with world.client().websocket_connect(WS, headers={"origin": ORIGIN}) as ws:
        ws.receive_json()
        ws.send_json({"type": "voice.text", "text": "Plan Kyoto"})
        reply = ws.receive_json()
    assert reply["type"] == "voice.transcript"
    assert reply["role"] == "agent" and "Plan Kyoto" in reply["text"]


def test_a_bad_message_gets_an_error_and_the_socket_stays_open() -> None:
    world = World()
    with world.client().websocket_connect(WS, headers={"origin": ORIGIN}) as ws:
        ws.receive_json()
        ws.send_text("this is not json")
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "voice.text"})  # missing the text
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "nope"})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "pong"})  # liveness: no reply
        ws.send_json({"type": "voice.text", "text": "still here"})
        assert ws.receive_json()["type"] == "voice.transcript"


def test_a_recording_over_two_megabytes_is_an_error_once_then_dropped() -> None:
    world = World()
    with world.client().websocket_connect(WS, headers={"origin": ORIGIN}) as ws:
        ws.receive_json()
        ws.send_json({"type": "voice.audio_start", "mime": "audio/webm"})
        for _ in range(3):
            ws.send_bytes(b"\0" * (1024 * 1024))
        assert ws.receive_json()["type"] == "error"
        ws.send_bytes(b"\0" * 1000)  # no second error
        ws.send_json({"type": "voice.audio_end"})
        ws.send_json({"type": "voice.text", "text": "ok"})
        assert ws.receive_json()["type"] == "voice.transcript"
        # A new utterance counts from zero again.
        ws.send_json({"type": "voice.audio_start", "mime": "audio/webm"})
        ws.send_bytes(b"\0" * 1000)
        ws.send_json({"type": "voice.text", "text": "again"})
        assert ws.receive_json()["type"] == "voice.transcript"


def test_a_ping_comes_and_a_silent_socket_is_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "PING_EVERY", 0.05)
    monkeypatch.setattr(api, "IDLE_LIMIT", 0.2)
    world = World()
    with world.client().websocket_connect(WS, headers={"origin": ORIGIN}) as ws:
        ws.receive_json()
        assert ws.receive_json() == {"type": "ping"}
        with pytest.raises(WebSocketDisconnect) as gone:
            while True:
                ws.receive_json()  # more pings, never answered
        assert gone.value.code == 4408


def test_answering_pings_keeps_the_socket_open(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "PING_EVERY", 0.05)
    monkeypatch.setattr(api, "IDLE_LIMIT", 0.2)
    world = World()
    with world.client().websocket_connect(WS, headers={"origin": ORIGIN}) as ws:
        ws.receive_json()
        for _ in range(8):  # 0.4 s: twice the idle limit
            assert ws.receive_json() == {"type": "ping"}
            ws.send_json({"type": "pong"})


# --- the controller and the broadcaster ---------------------------------------------------


class Recorder:
    """A controller that records what it is given and publishes a screen on a typed turn."""

    def __init__(self, user_id: UserId, store: StageStore, emit: Emit, publish: Emit) -> None:
        self.user_id, self.store, self.emit, self.publish = user_id, store, emit, publish
        self.seen: list[str] = []
        self.audio_bytes = 0
        self.started = self.closed = False

    async def start(self) -> None:
        self.started = True

    async def handle(self, message: ClientMessage) -> None:
        self.seen.append(message.type)
        if isinstance(message, TextTurnMsg):
            if message.text == "boom":
                raise RuntimeError("controller failed")
            await self.publish(PushMsg(screen=screen("pushed", message.text)))

    async def audio(self, chunk: bytes) -> None:
        self.audio_bytes += len(chunk)

    async def close(self) -> None:
        self.closed = True


def with_recorders(world: World) -> list[Recorder]:
    made: list[Recorder] = []

    def factory(user_id: UserId, store: StageStore, emit: Emit, publish: Emit) -> StageController:
        made.append(Recorder(user_id, store, emit, publish))
        return made[-1]

    api.install_controllers(world.app, factory)
    return made


def test_a_published_message_reaches_all_of_that_users_sockets_and_nobody_elses() -> None:
    world = World()
    made = with_recorders(world)
    with (
        world.client().websocket_connect(WS, headers={"origin": ORIGIN}) as first,
        world.client().websocket_connect(WS, headers={"origin": ORIGIN}) as second,
        world.client(BEN_TOKEN).websocket_connect(WS, headers={"origin": ORIGIN}) as bens,
    ):
        for ws in (first, second, bens):
            ws.receive_json()
        first.send_json({"type": "voice.text", "text": "Compare"})
        for ws in (first, second):
            got = ws.receive_json()
            assert (got["type"], got["screen"]["title"]) == ("stage.push", "Compare")
        bens.send_json({"type": "voice.text", "text": "Ben's own"})
        assert bens.receive_json()["screen"]["title"] == "Ben's own"
    assert made[0].user_id == world.ann.id and made[2].user_id == world.ben.id
    assert all(r.started and r.closed for r in made)  # started once, closed on disconnect


def test_the_controller_gets_messages_and_audio_but_not_pongs() -> None:
    world = World()
    made = with_recorders(world)
    with world.client().websocket_connect(WS, headers={"origin": ORIGIN}) as ws:
        ws.receive_json()
        ws.send_json({"type": "pong"})
        ws.send_json({"type": "voice.audio_start", "mime": "audio/webm"})
        ws.send_bytes(b"1234")
        ws.send_json({"type": "voice.audio_end"})
        ws.send_json({"type": "voice.barge_in"})
        ws.send_json({"type": "client.telemetry", "event": "opened", "screen_id": "s1"})
        ws.send_json({"type": "voice.text", "text": "x"})
        ws.receive_json()  # the push: everything before it has been handled
    assert sorted(made[0].seen) == sorted(
        ["voice.audio_start", "voice.audio_end", "voice.barge_in", "client.telemetry", "voice.text"]
    )
    assert made[0].audio_bytes == 4


def test_a_controller_that_fails_costs_an_error_not_the_socket() -> None:
    world = World()
    with_recorders(world)
    with world.client().websocket_connect(WS, headers={"origin": ORIGIN}) as ws:
        ws.receive_json()
        ws.send_json({"type": "voice.text", "text": "boom"})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "voice.text", "text": "fine"})
        assert ws.receive_json()["type"] == "stage.push"


def test_the_echo_controller_answers_only_typed_turns() -> None:
    sent: list[object] = []

    async def emit(message: Any) -> None:
        sent.append(message)

    controller = api.echo_controllers(UserId(uuid4()), InMemoryStageStore(), emit, emit)
    assert isinstance(controller, api.EchoController)
    import asyncio

    asyncio.run(controller.handle(TextTurnMsg(text="hi")))
    assert [type(m) for m in sent] == [TranscriptMsg]


# --- HTTP -------------------------------------------------------------------------------


def post(client: TestClient, path: str, body: Any, **headers: str) -> Any:
    base = {"origin": ORIGIN, "x-csrf-token": CSRF}
    return client.post(f"/api/unreleased/stage/{path}", json=body, headers={**base, **headers})


async def test_recent_lists_the_users_screens_pinned_first() -> None:
    world = World()
    for name in ("s1", "s2", "s3"):
        await world.store.save(world.ann.id, screen(name))
    await world.store.set_pinned(world.ann.id, "s1", True)
    await world.store.save(world.ben.id, screen("b1"))
    client = world.client()
    got = client.get("/api/unreleased/stage/recent")
    assert got.status_code == 200
    assert [s["screen_id"] for s in got.json()] == ["s1", "s3", "s2"]
    assert set(got.json()[0]) == {
        "screen_id",
        "template",
        "kind",
        "title",
        "crumb",
        "pinned",
        "created_at",
    }
    assert len(client.get("/api/unreleased/stage/recent?limit=1").json()) == 1
    assert client.get("/api/unreleased/stage/recent?limit=0").status_code == 422


def test_recent_needs_a_session_and_the_flag() -> None:
    assert World().client(None).get("/api/unreleased/stage/recent").status_code == 401
    assert World().client(GUEST_TOKEN).get("/api/unreleased/stage/recent").status_code == 403
    assert World(enabled=False).client().get("/api/unreleased/stage/recent").status_code == 404


async def test_pinning_a_screen_and_unpinning_it() -> None:
    world = World()
    await world.store.save(world.ann.id, screen("s1"))
    client = world.client()
    assert post(client, "s1/pin", {"pinned": True}).status_code == 204
    assert [s.pinned for s in await world.store.recent(world.ann.id)] == [True]
    assert post(client, "s1/pin", {"pinned": False}).status_code == 204
    assert [s.pinned for s in await world.store.recent(world.ann.id)] == [False]


async def test_pinning_another_users_or_a_missing_screen_is_404() -> None:
    world = World()
    await world.store.save(world.ben.id, screen("b1"))
    client = world.client()
    assert post(client, "b1/pin", {"pinned": True}).status_code == 404
    assert post(client, "nope/pin", {"pinned": True}).status_code == 404
    assert [s.pinned for s in await world.store.recent(world.ben.id)] == [False]


def test_pinning_is_checked_like_any_other_post() -> None:
    world = World()
    client = world.client()
    assert post(client, "s1/pin", {"pinned": True}, origin="https://evil.test").status_code == 403
    assert post(client, "s1/pin", {"pinned": True}, **{"x-csrf-token": "wrong"}).status_code == 403
    assert post(client, "s1/pin", {"pinned": "maybe"}).status_code == 422
    assert post(world.client(None), "s1/pin", {"pinned": True}).status_code == 401
    assert post(World(enabled=False).client(), "s1/pin", {"pinned": True}).status_code == 404


def test_the_routes_are_listed_where_the_walks_expect_them() -> None:
    from nexus.channels.web.routers import ROUTERS

    assert api.router in ROUTERS
    paths: Callable[[Any], set[str]] = lambda r: {getattr(x, "path", "") for x in r.routes}  # noqa: E731
    assert paths(api.router) == {
        "/api/unreleased/stage/ws",
        "/api/unreleased/stage/recent",
        "/api/unreleased/stage/{screen_id}/pin",
    }
