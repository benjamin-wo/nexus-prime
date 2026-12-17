"""A Stage brain wired to in-memory parts, driven turn by turn with timings.

The real controller, brain, ops and tools run over a memory store and a made-up trips source
(``stage_trips``), so the model is the only thing that can differ from production. Each turn is
timed from just before the controller gets the message, and every message the Stage sends is
stamped, so the first highlight and the first audio frame can be read off afterwards.
"""

import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, BaseCallbackHandler
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable

from nexus.domain.ledger import UserId
from nexus.evals import stage_cases
from nexus.evals.stage_trips import USER, MadeUpTrips, lisbon, porto
from nexus.unreleased.stage.brain import StageBrain, make_sources
from nexus.unreleased.stage.builders import Sources, areas_moodboard, compare_areas
from nexus.unreleased.stage.controller import (
    FeasibilityItinerary,
    NoTranscriber,
    StageControllerImpl,
)
from nexus.unreleased.stage.ops import InMemoryTripSaver, Speaker, new_screen
from nexus.unreleased.stage.ports import Emit
from nexus.unreleased.stage.schemas import (
    AudioMsg,
    NavMsg,
    OverlayMsg,
    ServerMessage,
    StageScreen,
    StageSummary,
    TargetMsg,
    TextTurnMsg,
    TranscriptMsg,
)

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)  # the brain's "today"
SpeakerFactory = Callable[[Emit], Speaker]
EDIT_TOOL = "edit_day"


class ModelCalls(BaseCallbackHandler):
    """Counts the chat-model calls a brain makes (the figure fast-path coverage is read from)."""

    run_inline = True

    def __init__(self) -> None:
        self.n = 0

    def on_chat_model_start(self, *args: Any, **kwargs: Any) -> None:
        self.n += 1


class StubModel(BaseChatModel):
    """A model that does what it was told and nothing more: replays one ``edit_day`` call (the
    reference answer of an edit case) when it has one, else just says "Okay."."""

    call: dict[str, Any] | None = None

    @property
    def _llm_type(self) -> str:
        return "stage-eval-stub"

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> Runnable[Any, Any]:
        return self

    def _answer(self, messages: list[BaseMessage]) -> ChatResult:
        asked = any(isinstance(m, ToolMessage) for m in messages)
        if self.call is None or asked:
            message = AIMessage(content="Okay.")
        else:
            calls = [{"name": EDIT_TOOL, "args": self.call, "id": f"call-{uuid4().hex[:8]}"}]
            message = AIMessage(content="", tool_calls=calls)
        return ChatResult(generations=[ChatGeneration(message=message)])

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> ChatResult:
        return self._answer(messages)

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return self._answer(messages)


class MemoryStore:
    """The screens of one user, in memory (a ``StageStore``)."""

    def __init__(self) -> None:
        self.screens: dict[str, StageScreen] = {}
        self.active_id: str | None = None

    async def active(self, user_id: UserId) -> StageScreen | None:
        return self.screens.get(self.active_id) if self.active_id else None

    async def recent(self, user_id: UserId, limit: int = 15) -> list[StageSummary]:
        shown = sorted(
            self.screens.values(), key=lambda s: (not s.pinned, -s.created_at.timestamp())
        )
        return [
            StageSummary(
                screen_id=s.screen_id,
                template=s.template,
                title=s.title,
                crumb=s.crumb,
                pinned=s.pinned,
                created_at=s.created_at,
            )
            for s in shown[:limit]
        ]

    async def get(self, user_id: UserId, screen_id: str) -> StageScreen | None:
        return self.screens.get(screen_id)

    async def save(self, user_id: UserId, screen: StageScreen, *, active: bool = True) -> None:
        self.screens[screen.screen_id] = screen
        if active:
            self.active_id = screen.screen_id

    async def set_pinned(self, user_id: UserId, screen_id: str, pinned: bool) -> bool:
        found = self.screens.get(screen_id)
        if found is None:
            return False
        self.screens[screen_id] = found.model_copy(update={"pinned": pinned})
        return True

    async def dismiss(self, user_id: UserId, screen_id: str) -> None:
        if self.active_id == screen_id:
            self.active_id = None

    async def log_event(
        self, user_id: UserId, screen_id: str, event: str, dwell_ms: int | None
    ) -> None:
        return None


@dataclass(slots=True)
class Turn:
    """One utterance: what the Stage sent (stamped, seconds from the turn's start), and the
    screen before and after."""

    text: str
    seconds: float
    model_calls: int
    sent: list[tuple[float, ServerMessage]]
    before: StageScreen | None
    after: StageScreen | None
    fillers_cached: frozenset[str] = field(default_factory=frozenset)

    def of[T: ServerMessage](self, kind: type[T]) -> list[tuple[float, T]]:
        return [(t, m) for t, m in self.sent if isinstance(m, kind)]

    @property
    def first_target(self) -> tuple[float, TargetMsg] | None:
        found = self.of(TargetMsg)
        return found[0] if found else None

    @property
    def highlight_s(self) -> float | None:
        first = self.first_target
        return first[0] if first else None

    @property
    def targeted(self) -> list[str]:
        """The anchors the first highlight lit (nothing for a turn with none)."""
        first = self.first_target
        return list(first[1].anchors) if first else []

    @property
    def said(self) -> list[str]:
        return [m.text for _, m in self.of(TranscriptMsg) if m.role == "agent"]

    @property
    def first_audio_s(self) -> float | None:
        frames = [t for t, m in self.of(AudioMsg) if m.pcm_b64]
        return frames[0] if frames else None

    @property
    def filler_first(self) -> bool | None:
        """Whether the turn's first spoken line was a cached filler (None: nothing spoken)."""
        said = self.said
        if not said:
            return None
        return said[0] in self.fillers_cached

    def navs(self) -> list[str]:
        return [m.action for _, m in self.of(NavMsg)]

    def overlays(self) -> list[str]:
        return [m.title for _, m in self.of(OverlayMsg) if m.open]


class StageRig:
    """One user's Stage: a real controller over a stubbed or real model."""

    def __init__(
        self,
        model: BaseChatModel,
        speaker_factory: SpeakerFactory | None = None,
        fillers_cached: frozenset[str] = frozenset(),
    ) -> None:
        self.calls = ModelCalls()
        existing = model.callbacks if isinstance(model.callbacks, list) else []
        counted = model.model_copy(update={"callbacks": [*existing, self.calls]})
        self.store = MemoryStore()
        self._log: list[tuple[float, ServerMessage]] = []
        self._cached = fillers_cached
        self.trips = MadeUpTrips(lisbon(), porto())
        speaker = speaker_factory(self._emit) if speaker_factory is not None else None
        self.controller = StageControllerImpl(
            USER,
            self.store,
            self._emit,
            self._emit,
            itinerary=FeasibilityItinerary(),
            brain=StageBrain(counted, make_sources(trips=self.trips), None, clock=lambda: NOW),
            transcriber=NoTranscriber(),
            trip_saver=InMemoryTripSaver(),
            speaker=speaker if speaker is not None else _Mute(),
        )

    async def _emit(self, message: ServerMessage) -> None:
        self._log.append((time.perf_counter(), message))

    async def say(self, text: str) -> Turn:
        """One spoken turn, to its end (the reply's audio included)."""
        before = await self.store.active(USER)
        mark, calls = len(self._log), self.calls.n
        started = time.perf_counter()
        await self.controller.handle(TextTurnMsg(text=text))
        await self.controller.wait_turn()
        ended = time.perf_counter()
        sent = [(t - started, m) for t, m in self._log[mark:]]
        after = await self.store.active(USER)
        return Turn(text, ended - started, self.calls.n - calls, sent, before, after, self._cached)

    async def stage(
        self, screen: stage_cases.Screen, day: int = 1, selected: str | None = None
    ) -> None:
        """Put a screen on the Stage the way production does (a user's own trip is opened by
        voice, with no model), and optionally tap one of its stops."""
        if screen == "itinerary":
            await self.say("open my Lisbon trip")
            if day > 1:
                await self.say(f"show day {day}")
        else:
            await self._demo(comparison=screen == "comparison")
        if selected is not None:
            active = await self.store.active(USER)
            found = [
                a
                for a in (active.anchors if active else [])
                if selected.casefold() in a.label.casefold()
            ]
            if active is None or not found:
                raise LookupError(f"no stop named {selected!r} to tap")
            self.controller.ops.mark_selected(active.screen_id, found[0])

    async def _demo(self, *, comparison: bool) -> None:
        sources = Sources(user_id=USER)
        built = await areas_moodboard(sources, "Kyoto", [])
        await self._push(built)
        if comparison:
            built = await compare_areas(sources, [("#1", "higashiyama"), ("#2", "okazaki")], [])
            await self._push(built)

    async def _push(self, built: Any) -> None:
        screen = new_screen(
            built.template,
            built.title,
            built.glasses_chip,
            built.crumb,
            built.anchors,
            built.payload,
            kind=getattr(built, "kind", None),
        )
        await self.controller.ops.push(screen)

    async def close(self) -> None:
        await self.controller.close()


class _Mute:
    async def speak(self, text: str, turn_id: str) -> None:
        return None

    async def stop(self) -> None:
        return None
