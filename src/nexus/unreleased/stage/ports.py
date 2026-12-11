"""The seams between the Stage socket, its storage and the demo's brain.

``api.py`` owns the socket: auth, the per-user hub, ping/prune, parsing frames. It builds one
``StageController`` per connection with ``ControllerFactory`` and hands it every parsed client
message and every binary audio frame. The controller (``controller.py``) answers through two
callbacks: ``emit`` sends to this connection only (voice audio, transcripts, status), and
``publish`` sends to every open socket of the user (stage changes), through the broadcaster.
"""

from collections.abc import Awaitable, Callable
from typing import Protocol

from nexus.domain.ledger import UserId
from nexus.unreleased.stage.schemas import ClientMessage, ServerMessage, StageScreen, StageSummary

Emit = Callable[[ServerMessage], Awaitable[None]]


class StageStore(Protocol):
    """Screens and telemetry, always scoped to one user (row-level security underneath)."""

    async def active(self, user_id: UserId) -> StageScreen | None: ...

    async def recent(self, user_id: UserId, limit: int = 15) -> list[StageSummary]:
        """Pinned first, then newest first; the active screen included."""
        ...

    async def get(self, user_id: UserId, screen_id: str) -> StageScreen | None: ...

    async def save(self, user_id: UserId, screen: StageScreen, *, active: bool = True) -> None:
        """Insert or replace the screen. ``active=True`` makes it the user's only active one."""
        ...

    async def set_pinned(self, user_id: UserId, screen_id: str, pinned: bool) -> bool:
        """False when the user has no such screen."""
        ...

    async def dismiss(self, user_id: UserId, screen_id: str) -> None:
        """No longer active; stays in recent."""
        ...

    async def log_event(
        self, user_id: UserId, screen_id: str, event: str, dwell_ms: int | None
    ) -> None: ...


class StageController(Protocol):
    async def start(self) -> None:
        """Called once after connect, before any message."""
        ...

    async def handle(self, message: ClientMessage) -> None: ...

    async def audio(self, chunk: bytes) -> None:
        """A binary frame between voice.audio_start and voice.audio_end."""
        ...

    async def close(self) -> None: ...


class ControllerFactory(Protocol):
    def __call__(
        self, user_id: UserId, store: StageStore, emit: Emit, publish: Emit
    ) -> StageController: ...
