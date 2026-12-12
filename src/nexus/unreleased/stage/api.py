"""HTTP and WebSocket surface of the unreleased Stage demo (``/api/unreleased/stage``).

Off unless ``STAGE_DEMO_ENABLED`` (the WebSocket closes 4404 before it is accepted, the HTTP
routes answer 404), and then only for users who have the ``stage`` feature on (``feature_on``,
ADR 0007): anyone else gets the same 4404 and 404 as when it is off. The socket is signed in
by the web app's own session cookie (the same session lookup the HTTP routes use), and the
browser's ``Origin`` must be ours: a cookie is sent to a WebSocket from any site, so the
origin is the CSRF check.

Close codes: 4401 not signed in, 4403 wrong origin or a guest, 4404 off, 4408 silent for too
long. One ``StageController`` per socket (``app.state.stage_controllers``, set with
``install_controllers``; a small echo one until the real one is installed) gets every parsed
client message; it answers this socket with ``emit`` and all the user's sockets with ``publish``.
"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from typing import Annotated, cast

import anyio
from anyio.abc import TaskGroup
from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, WebSocket
from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.websockets import WebSocketDisconnect, WebSocketState

from nexus.application.access import resolve_session
from nexus.application.clock import utcnow
from nexus.application.features import STAGE, feature_on, seed_owner_feature
from nexus.channels.web.security import COOKIE, Auth, WebRuntime
from nexus.domain.ledger import Role, UserId
from nexus.infra.db.uow import SqlUnitOfWork
from nexus.settings import Settings
from nexus.unreleased.stage.broadcaster import PostgresBroadcaster, StageBroadcaster
from nexus.unreleased.stage.ports import ControllerFactory, Emit, StageController, StageStore
from nexus.unreleased.stage.repository import PgStageStore
from nexus.unreleased.stage.schemas import (
    BargeInMsg,
    ClientMessage,
    ErrorMsg,
    PingMsg,
    PongMsg,
    ServerMessage,
    StageSummary,
    SyncMsg,
    TextTurnMsg,
    TranscriptMsg,
)
from nexus.unreleased.stage.spend import PgSpeechSpend
from nexus.unreleased.stage.wiring import stage_controllers

log = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """With the demo on, make the store and broadcaster (``app.state.stage_store`` and
    ``stage_broadcaster``) and start listening; stop with the app. With it off, nothing is made.
    FastAPI runs this inside the app's own lifespan, after it has set ``app.state.engine``; it
    lives here, not in ``main.py``, which is at its size limit."""
    engine: AsyncEngine | None = getattr(app.state, "engine", None)
    if not _enabled(app) or engine is None:
        yield
        return
    try:  # the owner has the Stage from the first start; a row they changed is left alone
        await seed_owner_feature(
            SqlUnitOfWork(engine), app.state.settings.admin_telegram_chat_id, STAGE, now=utcnow()
        )
    except Exception:
        log.exception("stage demo: could not seed the owner's switch")
    store = PgStageStore(engine)
    broadcaster = PostgresBroadcaster(engine, store)
    await broadcaster.start()
    app.state.stage_store = store
    app.state.stage_broadcaster = broadcaster
    try:
        if getattr(app.state, "stage_controllers", None) is not None:  # a test installed its own
            yield
            return
        web: WebRuntime | None = getattr(app.state, "web", None)
        spend = PgSpeechSpend(engine, clock=web.clock if web is not None else utcnow)
        async with stage_controllers(app.state.settings, web, speech_spend=spend) as f:
            install_controllers(app, f)
            yield
    finally:
        await broadcaster.stop()


router = APIRouter(prefix="/api/unreleased/stage", lifespan=_lifespan)

PING_EVERY = 25.0  # seconds between the server's pings
IDLE_LIMIT = 60.0  # seconds without any frame before the socket is closed
MAX_AUDIO_BYTES = 2 * 1024 * 1024  # one utterance
MAX_TEXT_BYTES = 64 * 1024  # one JSON frame

CLOSE_UNAUTHORIZED = 4401
CLOSE_FORBIDDEN = 4403
CLOSE_OFF = 4404
CLOSE_IDLE = 4408

_CLIENT: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)
_SERVER: TypeAdapter[ServerMessage] = TypeAdapter(ServerMessage)


# --- what the app holds -------------------------------------------------------------------


def install_controllers(app: FastAPI, factory: ControllerFactory) -> None:
    """Use ``factory`` to build the controller of every new socket."""
    app.state.stage_controllers = factory


def _enabled(app: FastAPI) -> bool:
    settings: Settings | None = getattr(app.state, "settings", None)
    return bool(settings and settings.stage_demo_enabled)


async def _allowed(app: FastAPI, web: WebRuntime, user_id: UserId) -> bool:
    """The Stage is on for this user: the global flag (the kill switch) and their own row."""
    return await feature_on(web.uow(), _enabled(app), user_id, STAGE)


def _store(app: FastAPI) -> StageStore | None:
    return cast("StageStore | None", getattr(app.state, "stage_store", None))


def _broadcaster(app: FastAPI) -> StageBroadcaster | None:
    return cast("StageBroadcaster | None", getattr(app.state, "stage_broadcaster", None))


class EchoController:
    """Stands in until the real controller is installed: a typed turn is answered with a
    transcript of what was said, and nothing else happens."""

    def __init__(self, emit: Emit) -> None:
        self._emit = emit

    async def start(self) -> None:
        return None

    async def handle(self, message: ClientMessage) -> None:
        if isinstance(message, TextTurnMsg):
            await self._emit(TranscriptMsg(role="agent", text=f"You said: {message.text}"))

    async def audio(self, chunk: bytes) -> None:
        return None

    async def close(self) -> None:
        return None


def echo_controllers(
    user_id: UserId, store: StageStore, emit: Emit, publish: Emit
) -> StageController:
    return EchoController(emit)


# --- one socket ---------------------------------------------------------------------------


class StageConnection:
    def __init__(self, websocket: WebSocket) -> None:
        self._ws = websocket
        self._lock = asyncio.Lock()  # one frame at a time on the wire
        self.last_seen = time.monotonic()
        self.busy = 0  # frames the controller is working on: not idle, whatever the wire

    async def emit(self, message: ServerMessage) -> None:
        """Send to this socket. A socket that has gone is not an error for the sender."""
        data = _SERVER.dump_json(message).decode()
        async with self._lock:
            if self._ws.application_state is not WebSocketState.CONNECTED:
                return
            try:
                await self._ws.send_text(data)
            except (WebSocketDisconnect, RuntimeError):
                log.debug("stage socket gone while sending")

    async def pinger(self) -> None:
        """Ping every ``PING_EVERY`` seconds; close once nothing has arrived for
        ``IDLE_LIMIT``."""
        while True:
            await anyio.sleep(PING_EVERY)
            if self.busy == 0 and time.monotonic() - self.last_seen > IDLE_LIMIT:
                await self._close(CLOSE_IDLE)
                return
            await self.emit(PingMsg())

    async def _close(self, code: int) -> None:
        async with self._lock:
            if self._ws.application_state is WebSocketState.CONNECTED:
                try:
                    await self._ws.close(code=code)
                except RuntimeError:
                    pass

    async def reader(self, controller: StageController, tasks: TaskGroup) -> None:
        audio_bytes = 0
        while True:
            frame = await self._ws.receive()
            if frame["type"] == "websocket.disconnect":
                return
            self.last_seen = time.monotonic()
            if (chunk := frame.get("bytes")) is not None:
                audio_bytes += len(chunk)
                if audio_bytes > MAX_AUDIO_BYTES:
                    if audio_bytes - len(chunk) <= MAX_AUDIO_BYTES:  # tell once
                        await self.emit(ErrorMsg(message="That recording is too long."))
                    continue  # the rest of this utterance is dropped
                await self._guard(controller.audio(chunk))
                continue
            text = frame.get("text")
            if text is None:
                continue
            if len(text) > MAX_TEXT_BYTES:
                await self.emit(ErrorMsg(message="That message is too large."))
                continue
            try:
                message = _CLIENT.validate_json(text)
            except ValidationError:
                await self.emit(ErrorMsg(message="That message was not understood."))
                continue
            if isinstance(message, PongMsg):
                continue  # liveness only: last_seen is already updated
            if message.type in {"voice.audio_start", "voice.audio_end"}:
                audio_bytes = 0
            if isinstance(message, BargeInMsg):
                # An interrupt: it must not wait behind the turn it interrupts.
                tasks.start_soon(self._interrupt, controller, message)
                continue
            await self._guard(controller.handle(message))

    async def _interrupt(self, controller: StageController, message: ClientMessage) -> None:
        await self._guard(controller.handle(message))

    async def _guard(self, work: Awaitable[None]) -> None:
        """Run the controller's work; whatever it raises becomes an error frame, and the
        socket stays open."""
        self.busy += 1
        try:
            await work
        except Exception:
            log.exception("stage controller failed")
            await self.emit(ErrorMsg(message="Something went wrong."))
        finally:
            self.busy -= 1
            self.last_seen = time.monotonic()


async def _sign_in(websocket: WebSocket, web: WebRuntime) -> UserId | None:
    """The user of the session cookie, with the same lookup the HTTP routes use; None for no
    cookie, an unknown, expired or revoked session, or a guest (who may only open shared
    trips)."""
    token = websocket.cookies.get(COOKIE)
    if not token:
        return None
    resolved = await resolve_session(web.uow(), token, now=web.clock())
    if resolved is None or resolved.user.role is Role.GUEST:
        return None
    return resolved.user.id


@router.websocket("/ws")
async def stage_socket(websocket: WebSocket, last_screen_id: str | None = None) -> None:
    # ``last_screen_id``: what the client last showed. Every connect sends the full sync, which
    # the client reconciles against it, so it is read but not needed here.
    app = websocket.app
    web: WebRuntime | None = getattr(app.state, "web", None)
    store, broadcaster = _store(app), _broadcaster(app)
    if not _enabled(app) or web is None or store is None or broadcaster is None:
        await websocket.close(code=CLOSE_OFF)
        return
    if websocket.headers.get("origin") != web.origin:
        await websocket.close(code=CLOSE_FORBIDDEN)
        return
    user_id = await _sign_in(websocket, web)
    if user_id is None:
        await websocket.close(code=CLOSE_UNAUTHORIZED)
        return
    if not await _allowed(app, web, user_id):  # signed in, but not switched on for them
        await websocket.close(code=CLOSE_OFF)
        return

    await websocket.accept()
    connection = StageConnection(websocket)

    async def publish(message: ServerMessage) -> None:
        await broadcaster.publish(user_id, message)

    factory: ControllerFactory = getattr(app.state, "stage_controllers", None) or echo_controllers
    controller = factory(user_id, store, connection.emit, publish)
    unsubscribe = await broadcaster.subscribe(user_id, connection.emit)
    try:
        await connection.emit(
            SyncMsg(active=await store.active(user_id), recent=await store.recent(user_id))
        )
        await controller.start()
        async with anyio.create_task_group() as tasks:

            async def until_done(work: Awaitable[None]) -> None:
                await work  # the first of the two to finish ends the other
                tasks.cancel_scope.cancel()

            tasks.start_soon(until_done, connection.pinger())
            tasks.start_soon(until_done, connection.reader(controller, tasks))
    except WebSocketDisconnect:
        pass
    finally:
        with anyio.CancelScope(shield=True):  # cleanup runs even when the socket was cancelled
            await unsubscribe()
            try:
                await controller.close()
            except Exception:
                log.exception("stage controller close failed")


# --- HTTP ---------------------------------------------------------------------------------


async def _on(request: Request, user_id: UserId) -> StageStore:
    """The store, or 404 while the demo is off or off for this user. Checked after the
    session, so a stranger gets the same 401 here as anywhere."""
    app = request.app
    store = _store(app)
    web: WebRuntime | None = getattr(app.state, "web", None)
    if store is None or web is None or not await _allowed(app, web, user_id):
        raise HTTPException(status_code=404)
    return store


@router.get("/recent")
async def recent(
    request: Request, auth: Auth, limit: Annotated[int, Query(ge=1, le=50)] = 15
) -> list[StageSummary]:
    return await (await _on(request, auth.user.id)).recent(auth.user.id, limit)


class PinBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pinned: bool


@router.post("/{screen_id}/pin", status_code=204)
async def pin(request: Request, screen_id: str, body: PinBody, auth: Auth) -> None:
    store = await _on(request, auth.user.id)
    if not await store.set_pinned(auth.user.id, screen_id, body.pinned):
        raise HTTPException(status_code=404, detail="no such screen")
