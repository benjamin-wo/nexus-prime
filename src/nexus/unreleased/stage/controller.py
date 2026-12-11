"""The per-connection Stage controller: what the server does after a client message is parsed.

``api.py`` builds one ``StageControllerImpl`` per socket (through ``make_controller_factory``)
and feeds it every parsed message and audio frame. Deterministic actions (taps, drags, undo) run
here directly; spoken or typed turns go to the injected ``Brain`` as a cancellable task, so
actions keep being handled while a turn is in flight. Everything that changes the screen goes
through ``StageOps``, the same API the brain's tools use.

Collaborators arrive as Protocols (feasibility, brain, transcriber, trip saver, speaker), so the
controller imports none of their implementations.
"""

import asyncio
import contextlib
import importlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Literal, Protocol
from uuid import uuid4

from nexus.domain.ledger import UserId
from nexus.unreleased.stage.ops import (
    InMemoryTripSaver,
    NoopSpeaker,
    Speaker,
    StageOps,
    TripSaver,
)
from nexus.unreleased.stage.ports import ControllerFactory, Emit, StageController, StageStore
from nexus.unreleased.stage.schemas import (
    ActionMsg,
    AudioEndMsg,
    AudioStartMsg,
    BargeInMsg,
    ClientMessage,
    DeepDiveReaderPayload,
    ErrorMsg,
    FeasibilityIssue,
    ItineraryDay,
    ItinerarySlot,
    ItineraryTimelinePayload,
    PongMsg,
    StageScreen,
    TelemetryMsg,
    TemplateId,
    TextTurnMsg,
    VoiceAnchor,
)
from nexus.unreleased.stage.undo import UndoLog

log = logging.getLogger(__name__)

AUDIO_CAP_BYTES = 2 * 1024 * 1024
RECALC_PILL = "Recalculating transit…"

TransitMode = Literal["walk", "transit", "drive"]
LegTime = Callable[[ItinerarySlot, ItinerarySlot, TransitMode], Awaitable[int | None]]


class Itinerary(Protocol):
    """Deterministic itinerary checks (``nexus.unreleased.stage.feasibility``)."""

    async def check_day(
        self, day: ItineraryDay, leg_time: LegTime | None
    ) -> tuple[ItineraryDay, list[FeasibilityIssue]]: ...

    def move_slot(self, day: ItineraryDay, slot_id: str, new_index: int) -> ItineraryDay: ...

    def apply_fix(self, day: ItineraryDay, slot_id: str, new_start: str) -> ItineraryDay: ...


class FeasibilityItinerary:
    """Adapter over the feasibility module, imported on first use."""

    @staticmethod
    def _module() -> Any:
        return importlib.import_module("nexus.unreleased.stage.feasibility")

    async def check_day(
        self, day: ItineraryDay, leg_time: LegTime | None
    ) -> tuple[ItineraryDay, list[FeasibilityIssue]]:
        result: tuple[ItineraryDay, list[FeasibilityIssue]] = await self._module().check_day(
            day, leg_time
        )
        return result

    def move_slot(self, day: ItineraryDay, slot_id: str, new_index: int) -> ItineraryDay:
        moved: ItineraryDay = self._module().move_slot(day, slot_id, new_index)
        return moved

    def apply_fix(self, day: ItineraryDay, slot_id: str, new_start: str) -> ItineraryDay:
        fixed: ItineraryDay = self._module().apply_fix(day, slot_id, new_start)
        return fixed


class Brain(Protocol):
    """The LLM turn. It changes the Stage only through ``ops``."""

    async def turn(self, text: str, ops: StageOps, turn_id: str) -> None: ...


class OfflineBrain:
    async def turn(self, text: str, ops: StageOps, turn_id: str) -> None:
        await ops.say("The planner isn't connected yet.")


class VoiceNotConfigured(Exception):
    """Raised by a transcriber that has no speech-to-text behind it."""


class Transcriber(Protocol):
    async def transcribe(self, audio: bytes, mime: str) -> str: ...


class NoTranscriber:
    async def transcribe(self, audio: bytes, mime: str) -> str:
        raise VoiceNotConfigured


def _find_day(itinerary: ItineraryTimelinePayload, day_key: str) -> ItineraryDay | None:
    return next((d for d in itinerary.days if d.key == day_key), None)


def _slot_positions(days: list[ItineraryDay]) -> dict[str, tuple[int, str, str]]:
    """slot_id -> (index in its day, start, anchor_ref)."""
    return {
        slot.slot_id: (i, slot.start, slot.anchor_ref)
        for day in days
        for i, slot in enumerate(day.slots)
    }


def _changed_refs(before: list[ItineraryDay], after: list[ItineraryDay]) -> list[str]:
    """Anchor refs (in ``after``) of slots whose index or start differ from ``before``."""
    old = _slot_positions(before)
    refs: list[str] = []
    for slot_id, (index, start, ref) in _slot_positions(after).items():
        previous = old.get(slot_id)
        if previous is None or previous[0] != index or previous[1] != start:
            refs.append(ref)
    return refs


def _undone_refs(restored: list[ItineraryDay], current: list[ItineraryDay]) -> list[str]:
    """Anchor refs (in ``restored``) of slots that differ from what is on screen now."""
    now = _slot_positions(current)
    refs: list[str] = []
    for slot_id, (index, start, ref) in _slot_positions(restored).items():
        seen = now.get(slot_id)
        if seen is None or seen[0] != index or seen[1] != start:
            refs.append(ref)
    return refs


def _sync_slot_anchors(anchors: list[VoiceAnchor], days: list[ItineraryDay]) -> list[VoiceAnchor]:
    """Keep slot anchors pointing at their slot after a reorder renumbers the refs."""
    slots = {slot.slot_id: slot for day in days for slot in day.slots}
    synced: list[VoiceAnchor] = []
    for anchor in anchors:
        slot = slots.get(anchor.entity_id) if anchor.entity_type == "slot" else None
        if slot is None:
            synced.append(anchor)
        else:
            synced.append(anchor.model_copy(update={"ref": slot.anchor_ref, "label": slot.title}))
    return synced


def _subject(screen: StageScreen) -> str:
    """What a deep dive is about: its area or place anchor, else its title."""
    for anchor in screen.anchors:
        if anchor.entity_type in ("area", "place"):
            return anchor.label
    return screen.title


class StageControllerImpl:
    def __init__(
        self,
        user_id: UserId,
        store: StageStore,
        emit: Emit,
        publish: Emit,
        *,
        itinerary: Itinerary,
        leg_time: LegTime | None = None,
        brain: Brain,
        transcriber: Transcriber,
        trip_saver: TripSaver,
        speaker: Speaker,
        undo: UndoLog | None = None,
    ) -> None:
        self._user_id = user_id
        self._store = store
        self._emit = emit
        self._itinerary = itinerary
        self._leg_time = leg_time
        self._brain = brain
        self._transcriber = transcriber
        self.ops = StageOps(
            user_id, store, emit, publish, undo, speaker=speaker, trip_saver=trip_saver
        )
        self._turn: asyncio.Task[None] | None = None
        self._audio: bytearray | None = None
        self._audio_mime = ""
        self._audio_overflow = False

    # --- lifecycle ---------------------------------------------------------------------

    async def start(self) -> None:
        await self.ops.status("idle")

    async def close(self) -> None:
        await self._cancel_turn()
        self._audio = None

    async def wait_turn(self) -> None:
        """Wait for the running turn to finish (tests, graceful shutdown)."""
        turn = self._turn
        if turn is not None:
            await asyncio.gather(turn, return_exceptions=True)

    # --- inbound -----------------------------------------------------------------------

    async def handle(self, message: ClientMessage) -> None:
        try:
            await self._dispatch(message)
        except Exception:
            log.exception("stage message failed: %s", message.type)
            await self._error("Something went wrong. Please try again.")

    async def audio(self, chunk: bytes) -> None:
        if self._audio is None:
            return
        if len(self._audio) + len(chunk) > AUDIO_CAP_BYTES:
            self._audio_overflow = True
            return
        self._audio.extend(chunk)

    async def _dispatch(self, message: ClientMessage) -> None:
        if isinstance(message, ActionMsg):
            await self._action(message)
        elif isinstance(message, TextTurnMsg):
            text = message.text.strip()
            if text:
                await self._start_turn(lambda turn_id: self._text_turn(text, turn_id))
        elif isinstance(message, AudioStartMsg):
            self._audio = bytearray()
            self._audio_mime = message.mime
            self._audio_overflow = False
        elif isinstance(message, AudioEndMsg):
            await self._audio_end()
        elif isinstance(message, BargeInMsg):
            await self._cancel_turn()
            await self.ops.status("listening")
        elif isinstance(message, TelemetryMsg):
            await self._store.log_event(
                self._user_id, message.screen_id, message.event, message.dwell_ms
            )
        elif isinstance(message, PongMsg):
            return

    # --- turns -------------------------------------------------------------------------

    async def _start_turn(self, run: Callable[[str], Awaitable[None]]) -> None:
        await self._cancel_turn()
        turn_id = f"turn_{uuid4().hex[:12]}"
        self.ops.turn_id = turn_id
        self._turn = asyncio.create_task(self._guard(run, turn_id))

    async def _guard(self, run: Callable[[str], Awaitable[None]], turn_id: str) -> None:
        try:
            await run(turn_id)
        except asyncio.CancelledError:
            raise
        except VoiceNotConfigured:
            await self._error("Voice isn't set up")
            await self._safe_idle()
        except Exception:
            log.exception("stage turn failed")
            await self._error("Something went wrong. Please try again.")
            await self._safe_idle()

    async def _cancel_turn(self) -> None:
        """Cancel the running turn and stop any speech that is still playing."""
        turn, self._turn = self._turn, None
        if turn is not None and not turn.done():
            turn.cancel()
            await asyncio.gather(turn, return_exceptions=True)
        try:
            await self.ops.stop_speaking()
        except Exception:
            log.exception("speaker.stop failed")

    async def _text_turn(self, text: str, turn_id: str) -> None:
        await self.ops.status("thinking")
        await self.ops.transcript("user", text)
        await self._brain.turn(text, self.ops, turn_id)
        await self.ops.status("idle")

    async def _audio_end(self) -> None:
        audio, mime, overflow = self._audio, self._audio_mime, self._audio_overflow
        self._audio = None
        if audio is None:
            return
        if overflow:
            await self._error("That recording was too long. Try a shorter one.")
            await self.ops.status("idle")
            return
        await self._start_turn(lambda turn_id: self._audio_turn(bytes(audio), mime, turn_id))

    async def _audio_turn(self, audio: bytes, mime: str, turn_id: str) -> None:
        await self.ops.status("transcribing")
        text = (await self._transcriber.transcribe(audio, mime)).strip()
        if not text:
            await self.ops.status("idle", "Didn't catch that")
            return
        await self._text_turn(text, turn_id)

    async def _safe_idle(self) -> None:
        with contextlib.suppress(Exception):
            await self.ops.status("idle")

    async def _settle(self) -> None:
        """Back to idle after a deterministic action, unless a turn is still running."""
        if self._turn is None or self._turn.done():
            await self.ops.status("idle")

    async def _error(self, message: str) -> None:
        try:
            await self._emit(ErrorMsg(message=message))
        except Exception:
            log.exception("could not report error to client")

    # --- actions -----------------------------------------------------------------------

    async def _action(self, msg: ActionMsg) -> None:
        action = msg.action
        if action in ("confirm", "cancel"):
            overlay_id = msg.payload.get("overlay_id")
            if not isinstance(overlay_id, str):
                await self._error("Missing overlay_id")
                return
            await self.ops.resolve_overlay(overlay_id, confirmed=action == "confirm")
            return
        if action == "recall":
            await self._recall(msg)
            return
        needs: tuple[TemplateId, ...] | None = (
            ("itinerary_timeline",)
            if action in ("reorder_slot", "apply_fix", "switch_tab")
            else None
        )
        screen = await self._load(msg.screen_id, needs)
        if screen is None:
            return
        if action == "select_anchor":
            await self._select(msg, screen)
        elif action in ("pin", "unpin"):
            await self._pin(screen, pinned=action == "pin")
        elif action == "dismiss":
            await self.ops.dismiss(screen.screen_id)
        elif action == "switch_tab":
            await self._switch_tab(msg, screen)
        elif action == "reorder_slot":
            await self._reorder(msg, screen)
        elif action == "apply_fix":
            await self._apply_fix(msg, screen)
        elif action == "undo":
            await self._undo(screen)

    async def _load(
        self, screen_id: str, templates: tuple[TemplateId, ...] | None
    ) -> StageScreen | None:
        screen = await self._store.get(self._user_id, screen_id)
        if screen is None:
            await self._error("That screen is no longer available.")
            return None
        if templates is not None and screen.template not in templates:
            await self._error("That action doesn't apply to this screen.")
            return None
        return screen

    async def _select(self, msg: ActionMsg, screen: StageScreen) -> None:
        anchor = await self.ops.resolve(msg.anchor or "", screen)
        if anchor is None:
            await self._error("Unknown anchor.")
            return
        self.ops.mark_selected(screen.screen_id, anchor)
        await self.ops.target([anchor.ref], screen=screen)

    async def _pin(self, screen: StageScreen, *, pinned: bool) -> None:
        if not await self._store.set_pinned(self._user_id, screen.screen_id, pinned):
            await self._error("That screen is no longer available.")
            return
        updated = screen.model_copy(update={"pinned": pinned})
        if screen.template == "deep_dive_reader":
            reader = DeepDiveReaderPayload.model_validate(screen.payload)
            payload = reader.model_copy(update={"pinned": pinned}).model_dump(mode="json")
            updated = updated.model_copy(update={"payload": payload})
            subject = _subject(screen)
            if pinned:
                self.ops.basecamp = subject
            elif self.ops.basecamp == subject:
                self.ops.basecamp = None
        await self.ops.patch(updated, [], undoable=False)

    async def _recall(self, msg: ActionMsg) -> None:
        target_id = msg.payload.get("target_screen_id")
        if not isinstance(target_id, str):
            await self._error("Missing target_screen_id")
            return
        if await self.ops.recall(target_id, from_screen_id=msg.screen_id) is None:
            await self._error("That screen is no longer available.")

    async def _switch_tab(self, msg: ActionMsg, screen: StageScreen) -> None:
        day_key = msg.payload.get("day_key")
        itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
        keys = [d.key for d in itinerary.days]
        if not isinstance(day_key, str) or day_key not in keys:
            await self._error("Unknown day.")
            return
        payload = itinerary.model_copy(update={"active_day": day_key}).model_dump(mode="json")
        await self.ops.patch(screen.model_copy(update={"payload": payload}), [], undoable=False)
        await self.ops.nav(
            "switch_tab",
            day_key,
            f"→ Day {keys.index(day_key) + 1}",
            screen_id=screen.screen_id,
        )

    async def _recompute(
        self,
        screen: StageScreen,
        itinerary: ItineraryTimelinePayload,
        old_day: ItineraryDay,
        new_day: ItineraryDay,
    ) -> None:
        """Re-run the feasibility check on one edited day and patch the result (undoable)."""
        checked, issues = await self._itinerary.check_day(new_day, self._leg_time)
        days = [checked if d.key == old_day.key else d for d in itinerary.days]
        kept = [i for i in itinerary.issues if i.day_key != old_day.key]
        updated = itinerary.model_copy(update={"days": days, "issues": [*kept, *issues]})
        patched = screen.model_copy(
            update={
                "payload": updated.model_dump(mode="json"),
                "anchors": _sync_slot_anchors(screen.anchors, days),
            }
        )
        await self.ops.patch(patched, _changed_refs([old_day], [checked]), undoable=True)

    async def _reorder(self, msg: ActionMsg, screen: StageScreen) -> None:
        day_key = msg.payload.get("day_key")
        slot_id = msg.payload.get("slot_id")
        new_index = msg.payload.get("new_index")
        if (
            not isinstance(day_key, str)
            or not isinstance(slot_id, str)
            or not isinstance(new_index, int)
            or isinstance(new_index, bool)
        ):
            await self._error("Bad reorder request.")
            return
        itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
        day = _find_day(itinerary, day_key)
        if day is None or all(s.slot_id != slot_id for s in day.slots):
            await self._error("Unknown stop.")
            return
        await self.ops.status("thinking", RECALC_PILL)
        try:
            moved = self._itinerary.move_slot(day, slot_id, new_index)
            await self._recompute(screen, itinerary, day, moved)
        finally:
            await self._settle()

    async def _apply_fix(self, msg: ActionMsg, screen: StageScreen) -> None:
        day_key = msg.payload.get("day_key")
        slot_id = msg.payload.get("slot_id")
        if not isinstance(day_key, str) or not isinstance(slot_id, str):
            await self._error("Bad fix request.")
            return
        itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
        day = _find_day(itinerary, day_key)
        issue = next(
            (
                i
                for i in itinerary.issues
                if i.day_key == day_key and i.slot_id == slot_id and i.suggested_start
            ),
            None,
        )
        if day is None or issue is None or issue.suggested_start is None:
            await self._error("There's no fix to apply.")
            return
        await self.ops.status("thinking", RECALC_PILL)
        try:
            fixed = self._itinerary.apply_fix(day, slot_id, issue.suggested_start)
            await self._recompute(screen, itinerary, day, fixed)
        finally:
            await self._settle()

    async def _undo(self, screen: StageScreen) -> None:
        previous = self.ops.undo.pop(screen.screen_id)
        if previous is None:
            await self.ops.status("idle", "Nothing to undo")
            return
        # Pinning and the open tab are not edits: keep them as they are now.
        restored = previous.model_copy(update={"pinned": screen.pinned})
        refs: list[str] = []
        if previous.template == "itinerary_timeline" and screen.template == "itinerary_timeline":
            before = ItineraryTimelinePayload.model_validate(previous.payload)
            now = ItineraryTimelinePayload.model_validate(screen.payload)
            refs = _undone_refs(before.days, now.days)
            active_day = (
                now.active_day
                if any(d.key == now.active_day for d in before.days)
                else before.active_day
            )
            payload = before.model_copy(update={"active_day": active_day})
            restored = restored.model_copy(update={"payload": payload.model_dump(mode="json")})
        await self.ops.patch(restored, refs, undoable=False)


def make_controller_factory(
    *,
    itinerary: Itinerary | None = None,
    leg_time: LegTime | None = None,
    brain: Brain | None = None,
    brain_factory: Callable[[UserId], Brain] | None = None,
    transcriber: Transcriber | None = None,
    trip_saver: TripSaver | None = None,
    speaker: Speaker | None = None,
    speaker_factory: Callable[[Emit], Speaker] | None = None,
) -> ControllerFactory:
    """A ``ControllerFactory`` with its collaborators injected.

    ``brain_factory`` (per user) and ``speaker_factory`` (per socket: the speaker streams audio
    to that socket's ``emit``) take precedence over the shared ``brain`` and ``speaker``.
    Defaults: feasibility module, ``OfflineBrain``, ``NoTranscriber``, an in-memory trip saver
    and a no-op speaker.
    """
    shared_itinerary: Itinerary = itinerary if itinerary is not None else FeasibilityItinerary()
    shared_transcriber: Transcriber = transcriber if transcriber is not None else NoTranscriber()
    shared_saver: TripSaver = trip_saver if trip_saver is not None else InMemoryTripSaver()

    def factory(user_id: UserId, store: StageStore, emit: Emit, publish: Emit) -> StageController:
        if brain_factory is not None:
            the_brain = brain_factory(user_id)
        else:
            the_brain = brain if brain is not None else OfflineBrain()
        if speaker_factory is not None:
            the_speaker = speaker_factory(emit)
        else:
            the_speaker = speaker if speaker is not None else NoopSpeaker()
        return StageControllerImpl(
            user_id,
            store,
            emit,
            publish,
            itinerary=shared_itinerary,
            leg_time=leg_time,
            brain=the_brain,
            transcriber=shared_transcriber,
            trip_saver=shared_saver,
            speaker=the_speaker,
        )

    return factory
