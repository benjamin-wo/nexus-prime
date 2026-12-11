"""Fan a message out to every open Stage socket of a user, across processes.

``publish(user, message)`` reaches each subscriber registered for that user, wherever its
process runs. ``InMemoryBroadcaster`` does it within one process (tests, no database).
``PostgresBroadcaster`` uses LISTEN/NOTIFY on the channel ``stage_<user uuid hex>``: one
dedicated connection per process listens, and a channel is added when the first socket of a user
connects and dropped when the last one goes. A NOTIFY payload is limited to 8 KB, so a message
over ``INLINE_LIMIT`` bytes travels as a pointer (``stage.ref``) and the receiver re-reads the
screen from the store, delivering it as a ``stage.push``.

``subscribe`` is async (adding a LISTEN is a round trip) and returns an async ``unsubscribe``.
"""

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from pydantic import TypeAdapter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.domain.ledger import UserId
from nexus.unreleased.stage.ports import StageStore
from nexus.unreleased.stage.schemas import PatchMsg, PushMsg, ServerMessage

log = logging.getLogger(__name__)

Callback = Callable[[ServerMessage], Awaitable[None]]
Unsubscribe = Callable[[], Awaitable[None]]

INLINE_LIMIT = 7_000  # bytes; Postgres refuses a NOTIFY payload of 8,000 or more
_MESSAGES: TypeAdapter[ServerMessage] = TypeAdapter(ServerMessage)


class StageBroadcaster(Protocol):
    async def start(self) -> None: ...

    async def stop(self) -> None: ...

    async def publish(self, user_id: UserId, message: ServerMessage) -> None: ...

    async def subscribe(self, user_id: UserId, callback: Callback) -> Unsubscribe: ...


class _Subscribers:
    """Callbacks per user; the sockets of one process."""

    def __init__(self) -> None:
        self._by_user: dict[UserId, dict[int, Callback]] = {}
        self._next = 0

    def add(self, user_id: UserId, callback: Callback) -> tuple[int, bool]:
        """The new subscription's key, and whether it is the user's first."""
        self._next += 1
        users = self._by_user.setdefault(user_id, {})
        users[self._next] = callback
        return self._next, len(users) == 1

    def remove(self, user_id: UserId, key: int) -> bool:
        """Whether that was the user's last."""
        users = self._by_user.get(user_id, {})
        users.pop(key, None)
        if not users:
            self._by_user.pop(user_id, None)
            return True
        return False

    def of(self, user_id: UserId) -> list[Callback]:
        return list(self._by_user.get(user_id, {}).values())

    def users(self) -> list[UserId]:
        return list(self._by_user)


async def _deliver(callbacks: list[Callback], message: ServerMessage) -> None:
    for callback in callbacks:
        try:
            await callback(message)
        except Exception:  # one dead socket must not stop the others
            log.warning("stage subscriber failed", exc_info=True)


class InMemoryBroadcaster:
    def __init__(self) -> None:
        self._subscribers = _Subscribers()

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def publish(self, user_id: UserId, message: ServerMessage) -> None:
        await _deliver(self._subscribers.of(user_id), message)

    async def subscribe(self, user_id: UserId, callback: Callback) -> Unsubscribe:
        key, _ = self._subscribers.add(user_id, callback)

        async def unsubscribe() -> None:
            self._subscribers.remove(user_id, key)

        return unsubscribe


def channel(user_id: UserId) -> str:
    return f"stage_{user_id.hex}"


class PostgresBroadcaster:
    def __init__(self, engine: AsyncEngine, store: StageStore) -> None:
        self._engine = engine
        self._store = store
        self._subscribers = _Subscribers()
        self._channels: dict[str, UserId] = {}  # channel -> user, for what is listened to
        self._lock = asyncio.Lock()  # LISTEN / UNLISTEN one at a time
        self._connection: Any = None  # the asyncpg connection, held for the process's life
        self._tasks: set[asyncio.Task[None]] = set()

    async def start(self) -> None:
        async with self._lock:
            if self._connection is not None:
                return
            raw = await self._engine.raw_connection()
            self._connection = raw.driver_connection
            raw.detach()  # ours for good, not the pool's
            self._connection.add_termination_listener(self._lost)
            for user_id in self._subscribers.users():
                await self._listen(user_id)

    async def stop(self) -> None:
        async with self._lock:
            connection, self._connection = self._connection, None
        for task in list(self._tasks):
            task.cancel()
        if connection is not None:
            connection.remove_termination_listener(self._lost)
            await connection.close()
        self._channels.clear()

    async def publish(self, user_id: UserId, message: ServerMessage) -> None:
        body = _MESSAGES.dump_json(message).decode()
        payload = body
        if len(body.encode()) > INLINE_LIMIT:
            if not isinstance(message, PushMsg | PatchMsg):
                log.warning("stage message of %s too large to publish", message.type)
                return
            ref: dict[str, object] = {"type": "stage.ref", "screen_id": message.screen.screen_id}
            if isinstance(message, PatchMsg):  # keep what makes it a patch: highlights and undo
                ref |= {
                    "kind": "patch",
                    "changed_refs": list(message.changed_refs),
                    "undoable": message.undoable,
                }
            payload = json.dumps(ref)
        async with self._engine.connect() as db:
            await db.execute(
                text("SELECT pg_notify(:channel, :payload)"),
                {"channel": channel(user_id), "payload": payload},
            )
            await db.commit()

    async def subscribe(self, user_id: UserId, callback: Callback) -> Unsubscribe:
        key, first = self._subscribers.add(user_id, callback)
        if first:
            async with self._lock:
                if self._connection is not None:
                    await self._listen(user_id)

        async def unsubscribe() -> None:
            if self._subscribers.remove(user_id, key):
                async with self._lock:
                    if self._connection is not None:
                        await self._unlisten(user_id)

        return unsubscribe

    # --- the listening connection ---

    async def _listen(self, user_id: UserId) -> None:
        name = channel(user_id)
        if name not in self._channels:
            await self._connection.add_listener(name, self._on_notify)
            self._channels[name] = user_id

    async def _unlisten(self, user_id: UserId) -> None:
        name = channel(user_id)
        if self._channels.pop(name, None) is not None:
            await self._connection.remove_listener(name, self._on_notify)

    def _on_notify(self, _connection: Any, _pid: int, name: str, payload: str) -> None:
        user_id = self._channels.get(name)
        if user_id is not None:
            task = asyncio.create_task(self._dispatch(user_id, payload))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _dispatch(self, user_id: UserId, payload: str) -> None:
        try:
            raw = json.loads(payload)
            if isinstance(raw, dict) and raw.get("type") == "stage.ref":
                screen = await self._store.get(user_id, str(raw.get("screen_id", "")))
                if screen is None:
                    return
                message: ServerMessage = (
                    PatchMsg(
                        screen=screen,
                        changed_refs=[str(r) for r in raw.get("changed_refs", [])],
                        undoable=bool(raw.get("undoable", False)),
                    )
                    if raw.get("kind") == "patch"
                    else PushMsg(screen=screen)
                )
            else:
                message = _MESSAGES.validate_python(raw)
        except Exception:
            log.warning("stage notification ignored", exc_info=True)
            return
        await _deliver(self._subscribers.of(user_id), message)

    def _lost(self, _connection: Any) -> None:
        if self._connection is not None:  # not a stop(): bring the listening back
            task = asyncio.create_task(self._reconnect())
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def _reconnect(self) -> None:
        delay = 1.0
        while True:
            async with self._lock:
                self._connection = None
                self._channels.clear()
            try:
                await self.start()
                return
            except Exception:
                log.warning("stage listener reconnect failed", exc_info=True)
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30.0)
