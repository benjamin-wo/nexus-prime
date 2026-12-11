"""``StageOps``: the one API through which anything changes the Stage.

The controller's deterministic actions (taps, drags, undo) and the LLM brain's tools both go
through this class, so every change validates its payload, lands in the store, is undoable where
it should be, and reaches every open socket the same way. The model never supplies an entity id:
it passes a spoken ref ("#2", "two", "Okazaki") and ``resolve`` returns the server-side anchor.
"""

import asyncio
import contextlib
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import uuid4

from nexus.agent.stage_views import kind_for_template
from nexus.domain.ledger import UserId
from nexus.unreleased.stage.ports import Emit, StageStore
from nexus.unreleased.stage.schemas import (
    DismissMsg,
    ItineraryTimelinePayload,
    NavAction,
    NavMsg,
    OverlayMsg,
    PatchMsg,
    PushMsg,
    StageScreen,
    StageSummary,
    TargetMsg,
    TemplateId,
    TranscriptMsg,
    VoiceAnchor,
    VoiceState,
    VoiceStatusMsg,
    validate_payload,
)
from nexus.unreleased.stage.undo import UndoLog

SELECTION_TTL_S = 60.0
DEFAULT_SAVE_TITLE = "Kyoto draft"
CHIP_MAX = 48

_NUMBER_WORDS = {
    "one": 1,
    "first": 1,
    "two": 2,
    "second": 2,
    "three": 3,
    "third": 3,
    "four": 4,
    "fourth": 4,
    "five": 5,
    "fifth": 5,
    "six": 6,
    "sixth": 6,
    "seven": 7,
    "seventh": 7,
    "eight": 8,
    "eighth": 8,
    "nine": 9,
    "ninth": 9,
    "ten": 10,
    "tenth": 10,
}
_REF_RE = re.compile(r"(?:number|no\.?|option|item|area|day|stop)?\s*#?\s*([a-z0-9]+)")
_ORDINAL_RE = re.compile(
    r"(?:the\s+)?(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last"
    r"|\d{1,2}(?:st|nd|rd|th))\s+(?:stop|one|place|item|slot|spot)"
)


class Speaker(Protocol):
    """Speech out. The real one (voice.py) streams ``AudioMsg`` frames to this socket."""

    async def speak(self, text: str, turn_id: str) -> None: ...

    async def stop(self) -> None: ...


@runtime_checkable
class TurnAwareSpeaker(Protocol):
    """A speaker that can keep "speaking" up across one turn's filler and reply."""

    def hold(self, turn_id: str) -> None: ...

    async def drain(self, turn_id: str) -> None: ...


DRAIN_TIMEOUT_S = 120.0


class NoopSpeaker:
    async def speak(self, text: str, turn_id: str) -> None:
        return None

    async def stop(self) -> None:
        return None


class TripSaver(Protocol):
    """Writes the draft through the existing trip code; returns a trip id or label."""

    async def save_draft(
        self, user_id: UserId, title: str, itinerary: ItineraryTimelinePayload
    ) -> str: ...


class InMemoryTripSaver:
    """Default saver: records drafts in memory (the demo works without the trip service)."""

    def __init__(self) -> None:
        self.saved: list[tuple[UserId, str, ItineraryTimelinePayload]] = []

    async def save_draft(
        self, user_id: UserId, title: str, itinerary: ItineraryTimelinePayload
    ) -> str:
        self.saved.append((user_id, title, itinerary))
        return f"draft_{len(self.saved)}"


ConfirmCallback = Callable[[], Awaitable[None]]


def new_screen(
    template: TemplateId,
    title: str,
    chip: str,
    crumb: str,
    anchors: list[VoiceAnchor],
    payload: dict[str, Any],
    *,
    pinned: bool = False,
    kind: str | None = None,
) -> StageScreen:
    """A fresh screen with a generated id and timestamp; the payload is checked on ``push``."""
    return StageScreen(
        screen_id=_new_id("scr"),
        template=template,
        kind=kind if kind is not None else kind_for_template(template),
        title=title,
        glasses_chip=chip[:CHIP_MAX],
        crumb=crumb,
        anchors=anchors,
        payload=payload,
        pinned=pinned,
        created_at=datetime.now(UTC),
    )


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


def parse_ref(ref: str) -> int | None:
    """The number in "#2", "2", "two" or "number two"; None when ``ref`` is not a number."""
    match = _REF_RE.fullmatch(ref.strip().casefold())
    if match is None:
        return None
    token = match.group(1)
    if token.isdigit():
        return int(token)
    return _NUMBER_WORDS.get(token)


def ordinal_ref(text: str) -> str | None:
    """ "the second stop" -> "2", "the last one" -> "last", "3rd place" -> "3"; else None."""
    found = _ORDINAL_RE.fullmatch(text.strip().casefold())
    if found is None:
        return None
    word = found.group(1)
    if word == "last":
        return word
    number = parse_ref(word) if word.isalpha() else int(word[:-2])
    return None if number is None else str(number)


def match_anchor(anchors: list[VoiceAnchor], ref: str) -> VoiceAnchor | None:
    """Deterministic anchor lookup: ref number first (also "the second stop", "the last
    one"), then label (exact, then unique partial)."""
    text = ref.strip().casefold()
    if not text:
        return None
    ordinal = ordinal_ref(text)
    if ordinal == "last":
        return anchors[-1] if anchors else None
    if ordinal is not None:
        text = f"#{ordinal}"
    for anchor in anchors:
        if anchor.ref.casefold() == text:
            return anchor
    number = parse_ref(text)
    if number is not None:
        for anchor in anchors:
            if anchor.ref == f"#{number}":
                return anchor
    for anchor in anchors:
        if anchor.label.casefold() == text:
            return anchor
    if len(text) >= 3:
        partial = [
            a
            for a in anchors
            if a.label.casefold() in text or (len(text) >= 4 and text in a.label.casefold())
        ]
        if len(partial) == 1:
            return partial[0]
    return None


class StageOps:
    """Everything that can change the Stage for one connection.

    ``emit`` reaches this socket only; ``publish`` reaches every open socket of the user.
    ``turn_id`` is set by the controller for the running turn and tags spoken audio.
    ``basecamp`` is the area the user pinned as their base ("Okazaki"), for the brain to use.
    """

    def __init__(
        self,
        user_id: UserId,
        store: StageStore,
        emit: Emit,
        publish: Emit,
        undo: UndoLog | None = None,
        *,
        speaker: Speaker | None = None,
        trip_saver: TripSaver | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.user_id = user_id
        self.store = store
        self.undo = undo if undo is not None else UndoLog()
        self.speaker: Speaker = speaker if speaker is not None else NoopSpeaker()
        self.trip_saver: TripSaver = trip_saver if trip_saver is not None else InMemoryTripSaver()
        self.basecamp: str | None = None
        self.turn_id: str = ""
        self._emit = emit
        self._publish = publish
        self._clock = clock
        self._selected: tuple[str, VoiceAnchor, float] | None = None
        self._pending: dict[str, ConfirmCallback | None] = {}

    # --- reads -------------------------------------------------------------------------

    async def active(self) -> StageScreen | None:
        return await self.store.active(self.user_id)

    async def recent(self, limit: int = 15) -> list[StageSummary]:
        return await self.store.recent(self.user_id, limit)

    async def resolve(self, ref: str, screen: StageScreen | None = None) -> VoiceAnchor | None:
        """The anchor a spoken ref points at on ``screen`` (default: the active one)."""
        target = screen if screen is not None else await self.active()
        if target is None:
            return None
        return match_anchor(target.anchors, ref)

    def mark_selected(self, screen_id: str, anchor: VoiceAnchor) -> None:
        """Remember the anchor the user just tapped, for "open this one"."""
        self._selected = (screen_id, anchor, self._clock())

    async def selected(self) -> VoiceAnchor | None:
        """The anchor tapped in the last 60 s on the screen that is still active."""
        if self._selected is None:
            return None
        screen_id, anchor, at = self._selected
        if self._clock() - at > SELECTION_TTL_S:
            self._selected = None
            return None
        current = await self.active()
        if current is None or current.screen_id != screen_id:
            return None
        return anchor

    # --- stage changes -----------------------------------------------------------------

    async def push(self, screen: StageScreen) -> StageScreen:
        """Validate, make active, and show a new screen on every socket."""
        updates: dict[str, Any] = {"payload": validate_payload(screen.template, screen.payload)}
        if not screen.screen_id:
            updates["screen_id"] = _new_id("scr")
        if getattr(screen, "created_at", None) is None:
            updates["created_at"] = datetime.now(UTC)
        screen = screen.model_copy(update=updates)
        await self.store.save(self.user_id, screen, active=True)
        await self._publish(PushMsg(screen=screen))
        return screen

    async def patch(
        self, screen: StageScreen, changed_refs: list[str], undoable: bool = True
    ) -> StageScreen:
        """Replace a screen in place; the previous version goes to the undo log if undoable."""
        screen = screen.model_copy(
            update={"payload": validate_payload(screen.template, screen.payload)}
        )
        if undoable:
            previous = await self.store.get(self.user_id, screen.screen_id)
            if previous is not None:
                self.undo.record(previous)
        current = await self.store.active(self.user_id)
        is_active = current is not None and current.screen_id == screen.screen_id
        await self.store.save(self.user_id, screen, active=is_active)
        await self._publish(
            PatchMsg(screen=screen, changed_refs=list(changed_refs), undoable=undoable)
        )
        return screen

    async def dismiss(self, screen_id: str) -> None:
        """Take a screen off the stage; it stays in recent."""
        await self.store.dismiss(self.user_id, screen_id)
        await self._publish(DismissMsg(screen_id=screen_id))

    async def target(
        self,
        refs: list[str],
        pill: str | None = None,
        screen: StageScreen | None = None,
    ) -> None:
        """Pulse anchors now, before any slow work. Unresolvable refs are dropped."""
        current = screen if screen is not None else await self.active()
        if current is None:
            return
        resolved: list[str] = []
        for ref in refs:
            anchor = match_anchor(current.anchors, ref)
            if anchor is not None and anchor.ref not in resolved:
                resolved.append(anchor.ref)
        if not resolved and pill is None:
            return
        await self._publish(
            TargetMsg(screen_id=current.screen_id, anchors=resolved, status_pill=pill)
        )

    async def nav(
        self,
        action: NavAction,
        target_id: str | None = None,
        echo: str | None = None,
        *,
        screen_id: str | None = None,
    ) -> None:
        if screen_id is None:
            current = await self.active()
            screen_id = current.screen_id if current is not None else (target_id or "")
        await self._publish(
            NavMsg(screen_id=screen_id, action=action, target_id=target_id, echo=echo)
        )

    async def recall(
        self, screen_id: str, *, from_screen_id: str | None = None
    ) -> StageScreen | None:
        """Bring back a recent screen as it was, with no refetch. None when it is unknown."""
        target = await self.store.get(self.user_id, screen_id)
        if target is None:
            return None
        await self.nav(
            "recall",
            screen_id,
            f"← {target.crumb}",
            screen_id=from_screen_id if from_screen_id is not None else screen_id,
        )
        await self.store.save(self.user_id, target, active=True)
        await self._publish(PushMsg(screen=target))
        return target

    # --- this socket only --------------------------------------------------------------

    async def status(self, state: VoiceState, pill: str | None = None) -> None:
        await self._emit(VoiceStatusMsg(state=state, pill=pill))

    async def transcript(
        self, role: Literal["user", "agent"], text: str, final: bool = True
    ) -> None:
        await self._emit(TranscriptMsg(role=role, text=text, final=final))

    async def say(self, text: str) -> None:
        """Show the agent's line and speak it."""
        await self.transcript("agent", text)
        await self.speaker.speak(text, self.turn_id)

    async def stop_speaking(self) -> None:
        await self.speaker.stop()

    def begin_turn(self, turn_id: str) -> None:
        """Start a turn: tag its audio, and keep the speaker from going idle mid-turn."""
        self.turn_id = turn_id
        if isinstance(self.speaker, TurnAwareSpeaker):
            self.speaker.hold(turn_id)

    async def drain_speech(self) -> None:
        """Wait until this turn's audio has all been sent (the last frame is out)."""
        if not isinstance(self.speaker, TurnAwareSpeaker):
            return
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(DRAIN_TIMEOUT_S):
                await self.speaker.drain(self.turn_id)

    # --- confirm sheets ----------------------------------------------------------------

    async def overlay(
        self,
        title: str,
        summary: str = "",
        lines: list[str] | None = None,
        confirm_label: str = "Confirm",
        on_confirm: ConfirmCallback | None = None,
    ) -> str:
        """Open a confirm sheet; ``on_confirm`` runs only if the user confirms it."""
        overlay_id = _new_id("ovl")
        self._pending[overlay_id] = on_confirm
        await self._publish(
            OverlayMsg(
                overlay_id=overlay_id,
                open=True,
                title=title,
                summary=summary,
                lines=lines or [],
                confirm_label=confirm_label,
            )
        )
        return overlay_id

    async def resolve_overlay(self, overlay_id: str, confirmed: bool) -> bool:
        """Close the sheet; run its callback if confirmed. False when the sheet is unknown."""
        known = overlay_id in self._pending
        callback = self._pending.pop(overlay_id, None)
        await self._publish(OverlayMsg(overlay_id=overlay_id, open=False))
        if confirmed and callback is not None:
            await callback()
        return known

    def has_pending_overlay(self, overlay_id: str) -> bool:
        return overlay_id in self._pending

    async def _latest_itinerary(self) -> StageScreen | None:
        """The most recent itinerary in recent screens, even when another screen is showing."""
        found = [s for s in await self.recent() if s.template == "itinerary_timeline"]
        if not found:
            return None
        newest = max(found, key=lambda s: s.created_at)
        return await self.store.get(self.user_id, newest.screen_id)

    async def _itinerary_to_save(self) -> StageScreen | None:
        screen = await self.active()
        if screen is None or screen.template != "itinerary_timeline":
            screen = await self._latest_itinerary()
        return screen

    async def save_title(self, title: str) -> str:
        """The name to save under: ``title``, or for the default one on a screen opened from
        the user's own trip, "<destination> (Stage plan)"."""
        screen = await self._itinerary_to_save()
        if screen is not None and title == DEFAULT_SAVE_TITLE:
            itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
            if itinerary.source_trip is not None:
                return f"{itinerary.city} (Stage plan)"
        return title

    async def offer_save(self, title: str) -> str | None:
        """Open the save-draft confirm sheet for the active itinerary; None if there is none.

        Confirming always makes a new trip; a trip the screen was opened from is not changed.
        """
        screen = await self._itinerary_to_save()
        if screen is None:
            await self.say("There's no itinerary to save yet.")
            return None
        itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
        stops = sum(len(day.slots) for day in itinerary.days)
        lines = [f"{day.label}: {len(day.slots)} stops" for day in itinerary.days]
        if itinerary.source_trip is not None:
            lines.insert(0, f"Saved as a new trip. Your {itinerary.city} trip stays as it is.")
        if itinerary.days:
            first = itinerary.days[0]
            lines += [f"{slot.start}  {slot.title}" for slot in first.slots]

        async def save() -> None:
            await self.trip_saver.save_draft(self.user_id, title, itinerary)
            await self.say(f"Saved {title}.")

        return await self.overlay(
            title=f"Save “{title}”?",
            summary=f"{len(itinerary.days)} days, {stops} stops in {itinerary.city}",
            lines=lines,
            confirm_label="Save draft",
            on_confirm=save,
        )
