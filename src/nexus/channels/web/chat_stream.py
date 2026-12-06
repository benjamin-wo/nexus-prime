"""A chat turn as a server-sent event stream: what Nexus is doing as it goes, then the replies.

Frames, each ``event: <name>`` and one line of JSON as ``data``:

- ``heard``   ``{"text": "Lunch at Maxwell 8.40"}`` the transcript of a recording, the
  first frame of a spoken turn (``POST /api/chat/talk``) and only there, sent as soon as
  speech to text returns so the caption shows before Nexus has answered. Never logged.
- ``step``    ``{"label": "Logging the expense", "state": "running" | "done"}``
- ``view.show``  a view from the catalog (ADR 0002) that a tool which answered opened, sent
  after the tool's ``done`` step and before the reply: ``{"view_id":
  "travel.trip_budget:<id>", "view", "version", "params", "focus" (true when the view
  should take the centre of the canvas, false for one only added to the strip; ``present``
  can set it), "topic", "as_of" (ISO 8601, UTC), "summary" (headline figures worked out in code, or
  null), "message_id" (the turn's ref)}``. The same ``view_id`` again updates that view.
  Only when views are switched on (``settings.panels_enabled``); off, the stream is what
  it was.
- ``replies`` the same list ``POST /api/chat`` returns (the last frame of a turn)
- ``error``   ``{"detail": "..."}`` (the last frame, when the turn failed, or when a
  recording gave no words, in which case no turn ran)

Lines starting with ``:`` are comments (the first one opens the stream; later ones keep it
alive through proxies while a slow model call runs); readers skip them.

The turn runs as a task of its own, not inside the response: a browser that goes away
mid-turn (a closed tab, a dropped connection) doesn't cancel it half-way. It runs to its
end and its replies are kept in the chat history like any other turn's. Only an explicit
Stop (``AgentService.request_stop``) ends it early.

A spoken turn's recording is checked and transcribed before the stream opens, so a refusal
(413, 415, 429, 503) is an ordinary HTTP error; a recording that gives no words opens the
stream and ends it with ``error``, with no turn run. Otherwise the turn is the same kind of
task, run shaped for the ear (see ``AgentService.handle_heard``).
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from fastapi.responses import StreamingResponse

from nexus.agent.progress import Step, StepSink, ViewSink
from nexus.agent.service import AgentService, Heard, Reply
from nexus.agent.views import ViewRef
from nexus.domain.errors import NexusError
from nexus.domain.ledger import UserId

log = logging.getLogger(__name__)

# A comment this often while nothing else is sent, so no proxy decides the stream is dead.
KEEPALIVE_SECONDS = 15.0
HEADERS = {
    "Cache-Control": "no-cache",
    # nginx-style proxies: send each frame as it is written.
    "X-Accel-Buffering": "no",
}
UNEXPECTED = "Something went wrong on our side. Please try again."

# Strong references: a task nobody holds can be collected before it finishes.
_turns: set[asyncio.Task[None]] = set()

type Frame = tuple[str, Any]


def frame(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


# Runs the turn with the stream's sinks and returns the service's replies.
type Run = Callable[[StepSink, ViewSink | None], Awaitable[list[Reply]]]


def stream_turn(
    service: AgentService,
    user: UserId,
    message: str,
    ref: str,
    *,
    replies: Callable[[list[Reply]], list[dict[str, Any]]],
    views: bool = False,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> StreamingResponse:
    """Run the turn in the background and stream its steps and replies. ``replies`` turns
    the service's replies into the JSON-ready list ``POST /api/chat`` sends. ``views`` is
    ``settings.panels_enabled``: when off, no view frame is sent. ``clock`` says when a
    view's data was read."""

    async def run(on_step: StepSink, on_view: ViewSink | None) -> list[Reply]:
        return await service.handle_text(user, message, ref, on_step=on_step, on_view=on_view)

    return _stream(run, ref, replies=replies, views=views, clock=clock)


def stream_talk(
    service: AgentService,
    user: UserId,
    heard: Heard,
    ref: str,
    *,
    replies: Callable[[list[Reply]], list[dict[str, Any]]],
    views: bool = False,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> StreamingResponse:
    """A spoken turn: ``heard`` first, then the turn as ``stream_turn`` streams it, run
    as a spoken turn (see ``AgentService.handle_heard``)."""

    async def run(on_step: StepSink, on_view: ViewSink | None) -> list[Reply]:
        return await service.handle_heard(user, heard, ref, on_step=on_step, on_view=on_view)

    return _stream(
        run, ref, replies=replies, views=views, clock=clock, first=[("heard", {"text": heard.text})]
    )


def stream_refusal(detail: str) -> StreamingResponse:
    """A stream that says only why no turn ran (``error``, then the end): for a recording
    that gave no words. Nothing is run."""
    return _stream(None, "", replies=lambda done: [], first=[("error", {"detail": detail})])


def _stream(
    run: Run | None,
    ref: str,
    *,
    replies: Callable[[list[Reply]], list[dict[str, Any]]],
    views: bool = False,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    first: list[Frame] | None = None,
) -> StreamingResponse:
    """Stream ``first`` and then what ``run`` produces; with no ``run``, only ``first``.
    The turn is a task of its own, so a dropped browser doesn't cancel it."""
    queue: asyncio.Queue[Frame | None] = asyncio.Queue()
    for item in first or []:
        queue.put_nowait(item)

    async def on_step(step: Step) -> None:
        queue.put_nowait(("step", {"label": step.label, "state": step.state}))

    async def on_view(view: ViewRef) -> None:
        queue.put_nowait(("view.show", view.event(ref, clock().astimezone(UTC))))

    async def turn() -> None:
        try:
            if run is not None:
                done = await run(on_step, on_view if views else None)
                queue.put_nowait(("replies", replies(done)))
        except NexusError as exc:
            queue.put_nowait(("error", {"detail": str(exc)}))
        except Exception:
            log.exception("chat turn failed")
            queue.put_nowait(("error", {"detail": UNEXPECTED}))
        finally:
            queue.put_nowait(None)

    task = asyncio.create_task(turn())
    _turns.add(task)
    task.add_done_callback(_turns.discard)

    async def frames() -> AsyncIterator[str]:
        yield ": open\n\n"
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), KEEPALIVE_SECONDS)
            except TimeoutError:
                yield ": keep-alive\n\n"
                continue
            if item is None:
                return
            yield frame(*item)

    return StreamingResponse(frames(), media_type="text/event-stream", headers=HEADERS)
