import asyncio
from typing import Any

from nexus.unreleased.stage.controller import (
    AUDIO_CAP_BYTES,
    FeasibilityItinerary,
    StageControllerImpl,
    VoiceNotConfigured,
    make_controller_factory,
)
from nexus.unreleased.stage.ops import StageOps
from nexus.unreleased.stage.schemas import (
    ActionKind,
    ActionMsg,
    AudioEndMsg,
    AudioStartMsg,
    BargeInMsg,
    DeepDiveReaderPayload,
    ItineraryTimelinePayload,
    TelemetryMsg,
    TextTurnMsg,
)

from .stage_fakes import (
    USER,
    FakeItinerary,
    FakeSaver,
    FakeSpeaker,
    FakeStore,
    Wire,
    itinerary_screen,
    moodboard,
    reader,
    slot_starts,
)


class Setup:
    def __init__(self, brain: Any = None, transcriber: Any = None) -> None:
        self.store = FakeStore()
        self.wire = Wire()
        self.speaker = FakeSpeaker()
        self.saver = FakeSaver()
        self.itinerary = FakeItinerary()
        self.brain = brain if brain is not None else ScriptBrain()
        self.transcriber = transcriber if transcriber is not None else FakeTranscriber("")

        async def leg_time(a: Any, b: Any, mode: Any) -> int | None:
            return 10

        self.leg_time = leg_time
        self.controller = StageControllerImpl(
            USER,
            self.store,
            self.wire.emit,
            self.wire.publish,
            itinerary=self.itinerary,
            leg_time=leg_time,
            brain=self.brain,
            transcriber=self.transcriber,
            trip_saver=self.saver,
            speaker=self.speaker,
        )

    async def act(
        self, screen_id: str, action: ActionKind, anchor: str | None = None, **payload: Any
    ) -> None:
        await self.controller.handle(
            ActionMsg(screen_id=screen_id, action=action, anchor=anchor, payload=payload)
        )

    async def seed(self, *screens: Any) -> None:
        for screen in screens:
            await self.store.save(USER, screen)


class ScriptBrain:
    """Records turns; optionally blocks on a gate or raises."""

    def __init__(self, *, gate: asyncio.Event | None = None, fail: bool = False) -> None:
        self.texts: list[str] = []
        self.cancelled: list[str] = []
        self.finished: list[str] = []
        self.gate = gate
        self.fail = fail

    async def turn(self, text: str, ops: StageOps, turn_id: str) -> None:
        self.texts.append(text)
        if self.fail:
            raise RuntimeError("model exploded")
        if self.gate is not None:
            try:
                await self.gate.wait()
            except asyncio.CancelledError:
                self.cancelled.append(text)
                raise
        await ops.say(f"ok: {text}")
        self.finished.append(text)


class FakeTranscriber:
    def __init__(self, text: str) -> None:
        self.text = text
        self.calls: list[tuple[bytes, str]] = []

    async def transcribe(self, audio: bytes, mime: str) -> str:
        self.calls.append((audio, mime))
        return self.text


class UnconfiguredTranscriber:
    async def transcribe(self, audio: bytes, mime: str) -> str:
        raise VoiceNotConfigured


def states(wire: Wire) -> list[tuple[str, str | None]]:
    return [(m.state, m.pill) for m in wire.of("voice.status")]


async def settle() -> None:
    for _ in range(5):
        await asyncio.sleep(0)


# --- lifecycle and turns -------------------------------------------------------------------


async def test_start_emits_idle() -> None:
    s = Setup()
    await s.controller.start()
    assert states(s.wire) == [("idle", None)]
    assert s.wire.published == []


async def test_text_turn_runs_the_brain_between_thinking_and_idle() -> None:
    s = Setup()
    await s.controller.handle(TextTurnMsg(text="Plan 4 days in Kyoto"))
    await s.controller.wait_turn()
    assert s.brain.texts == ["Plan 4 days in Kyoto"]
    kinds = [m.type for m in s.wire.emitted]
    assert kinds == ["voice.status", "voice.transcript", "voice.transcript", "voice.status"]
    assert states(s.wire) == [("thinking", None), ("idle", None)]
    assert [m.role for m in s.wire.of("voice.transcript")] == ["user", "agent"]
    [(text, turn_id)] = s.speaker.spoken
    assert text == "ok: Plan 4 days in Kyoto" and turn_id.startswith("turn_")


async def test_default_offline_brain_says_planner_is_not_connected() -> None:
    wire, store = Wire(), FakeStore()
    controller = make_controller_factory(itinerary=FakeItinerary())(
        USER, store, wire.emit, wire.publish
    )
    assert isinstance(controller, StageControllerImpl)
    await controller.handle(TextTurnMsg(text="hello"))
    await controller.wait_turn()
    texts = [m.text for m in wire.of("voice.transcript")]
    assert texts == ["hello", "The planner isn't connected yet."]


async def test_a_second_turn_cancels_the_first_and_stops_the_speaker() -> None:
    gate = asyncio.Event()
    s = Setup(brain=ScriptBrain(gate=gate))
    await s.controller.handle(TextTurnMsg(text="first"))
    await settle()
    assert s.brain.texts == ["first"]
    await s.controller.handle(TextTurnMsg(text="second"))
    assert s.brain.cancelled == ["first"]
    assert s.speaker.stops >= 1
    gate.set()
    await s.controller.wait_turn()
    assert s.brain.finished == ["second"]
    assert [m.text for m in s.wire.of("voice.transcript") if m.role == "agent"] == ["ok: second"]
    assert states(s.wire)[-1] == ("idle", None)


async def test_barge_in_stops_speech_cancels_the_turn_and_listens() -> None:
    gate = asyncio.Event()
    s = Setup(brain=ScriptBrain(gate=gate))
    await s.controller.handle(TextTurnMsg(text="long answer"))
    await settle()
    stops = s.speaker.stops
    await s.controller.handle(BargeInMsg())
    assert s.speaker.stops == stops + 1
    assert s.brain.cancelled == ["long answer"]
    assert states(s.wire)[-1] == ("listening", None)
    await s.controller.wait_turn()
    assert states(s.wire)[-1] == ("listening", None)  # no stray idle from the cancelled turn


async def test_target_is_published_before_the_brains_slow_work() -> None:
    gate = asyncio.Event()

    class CompareBrain:
        async def turn(self, text: str, ops: StageOps, turn_id: str) -> None:
            await ops.target(["#1", "#2"], pill="Comparing")
            await gate.wait()  # the slow part: tools, model
            await ops.push(moodboard("scr_compare"))

    s = Setup(brain=CompareBrain())
    await s.seed(moodboard())
    await s.controller.handle(TextTurnMsg(text="Compare #1 and #2"))
    await settle()
    assert [m.type for m in s.wire.published] == ["stage.target"]
    assert s.wire.published[0].anchors == ["#1", "#2"]
    gate.set()
    await s.controller.wait_turn()
    assert [m.type for m in s.wire.published] == ["stage.target", "stage.push"]


async def test_a_failing_turn_reports_an_error_and_the_controller_keeps_working() -> None:
    s = Setup(brain=ScriptBrain(fail=True))
    await s.controller.handle(TextTurnMsg(text="boom"))
    await s.controller.wait_turn()
    assert [m.message for m in s.wire.of("error")] == ["Something went wrong. Please try again."]
    assert states(s.wire)[-1] == ("idle", None)
    s.brain.fail = False
    await s.controller.handle(TextTurnMsg(text="again"))
    await s.controller.wait_turn()
    assert s.brain.finished == ["again"]


async def test_a_failing_action_reports_an_error_and_does_not_raise() -> None:
    s = Setup()
    await s.seed(moodboard())
    s.store.fail_get = True
    await s.act("scr_mood", "select_anchor", "#1")
    assert len(s.wire.of("error")) == 1
    s.store.fail_get = False
    await s.act("scr_mood", "select_anchor", "#1")
    assert len(s.wire.of("stage.target")) == 1


async def test_actions_are_handled_while_a_turn_is_running() -> None:
    gate = asyncio.Event()
    s = Setup(brain=ScriptBrain(gate=gate))
    await s.seed(moodboard())
    await s.controller.handle(TextTurnMsg(text="slow"))
    await settle()
    await s.act("scr_mood", "select_anchor", "#2")
    assert len(s.wire.of("stage.target")) == 1
    gate.set()
    await s.controller.wait_turn()


# --- audio ---------------------------------------------------------------------------------


async def test_audio_is_transcribed_then_runs_as_a_turn() -> None:
    s = Setup(transcriber=FakeTranscriber("Show Day 2"))
    await s.controller.handle(AudioStartMsg(mime="audio/webm;codecs=opus"))
    await s.controller.audio(b"abc")
    await s.controller.audio(b"def")
    await s.controller.handle(AudioEndMsg())
    await s.controller.wait_turn()
    assert s.transcriber.calls == [(b"abcdef", "audio/webm;codecs=opus")]
    assert s.brain.texts == ["Show Day 2"]
    assert [st for st, _ in states(s.wire)] == ["transcribing", "thinking", "idle"]


async def test_empty_transcript_goes_idle_with_a_pill() -> None:
    s = Setup(transcriber=FakeTranscriber("  "))
    await s.controller.handle(AudioStartMsg(mime="audio/webm"))
    await s.controller.audio(b"x")
    await s.controller.handle(AudioEndMsg())
    await s.controller.wait_turn()
    assert s.brain.texts == []
    assert states(s.wire)[-1] == ("idle", "Didn't catch that")


async def test_audio_without_voice_set_up_reports_it() -> None:
    s = Setup(transcriber=UnconfiguredTranscriber())
    await s.controller.handle(AudioStartMsg(mime="audio/webm"))
    await s.controller.audio(b"x")
    await s.controller.handle(AudioEndMsg())
    await s.controller.wait_turn()
    assert [m.message for m in s.wire.of("error")] == ["Voice isn't set up"]
    assert states(s.wire)[-1] == ("idle", None)


async def test_audio_beyond_the_cap_is_rejected() -> None:
    s = Setup(transcriber=FakeTranscriber("hi"))
    await s.controller.handle(AudioStartMsg(mime="audio/webm"))
    await s.controller.audio(b"x" * AUDIO_CAP_BYTES)
    await s.controller.audio(b"y")
    await s.controller.handle(AudioEndMsg())
    await s.controller.wait_turn()
    assert s.transcriber.calls == []
    assert len(s.wire.of("error")) == 1
    await s.controller.audio(b"stray")  # no recording open: ignored


async def test_a_new_recording_cancels_the_running_turn() -> None:
    gate = asyncio.Event()
    s = Setup(brain=ScriptBrain(gate=gate), transcriber=FakeTranscriber("next"))
    await s.controller.handle(TextTurnMsg(text="first"))
    await settle()
    await s.controller.handle(AudioStartMsg(mime="audio/webm"))
    await s.controller.audio(b"x")
    await s.controller.handle(AudioEndMsg())
    assert s.brain.cancelled == ["first"]
    gate.set()
    await s.controller.wait_turn()
    assert s.brain.finished == ["next"]


# --- telemetry and selection ---------------------------------------------------------------


async def test_telemetry_is_logged() -> None:
    s = Setup()
    await s.controller.handle(TelemetryMsg(event="glanced", screen_id="scr_mood", dwell_ms=420))
    assert s.store.events == [("scr_mood", "glanced", 420)]


async def test_select_anchor_pulses_and_is_remembered() -> None:
    s = Setup()
    await s.seed(moodboard())
    await s.act("scr_mood", "select_anchor", "#2")
    [target] = s.wire.of("stage.target")
    assert (target.screen_id, target.anchors) == ("scr_mood", ["#2"])
    selected = await s.controller.ops.selected()
    assert selected is not None and selected.label == "Okazaki"
    assert s.wire.emitted == []


async def test_select_unknown_anchor_is_an_error() -> None:
    s = Setup()
    await s.seed(moodboard())
    await s.act("scr_mood", "select_anchor", "#9")
    assert len(s.wire.of("error")) == 1 and s.wire.of("stage.target") == []


# --- pin, dismiss, recall, tabs ------------------------------------------------------------


async def test_pin_and_unpin_the_reader_sets_basecamp() -> None:
    s = Setup()
    await s.seed(reader())
    await s.act("scr_reader", "pin")
    assert s.store.pinned["scr_reader"] is True
    [patch] = s.wire.of("stage.patch")
    assert patch.screen.pinned and not patch.undoable and patch.changed_refs == []
    assert DeepDiveReaderPayload.model_validate(patch.screen.payload).pinned is True
    assert s.controller.ops.basecamp == "Okazaki"
    assert s.controller.ops.undo.pop("scr_reader") is None
    await s.act("scr_reader", "unpin")
    assert s.store.pinned["scr_reader"] is False
    assert s.controller.ops.basecamp is None
    assert (
        DeepDiveReaderPayload.model_validate(s.store.screens["scr_reader"].payload).pinned is False
    )


async def test_pin_a_non_reader_screen_does_not_set_basecamp() -> None:
    s = Setup()
    await s.seed(moodboard())
    await s.act("scr_mood", "pin")
    assert s.store.pinned["scr_mood"] is True
    assert s.controller.ops.basecamp is None
    assert s.wire.of("stage.patch")[0].screen.pinned


async def test_dismiss() -> None:
    s = Setup()
    await s.seed(moodboard())
    await s.act("scr_mood", "dismiss")
    assert s.store.dismissed == ["scr_mood"]
    assert [m.screen_id for m in s.wire.of("stage.dismiss")] == ["scr_mood"]


async def test_recall_pushes_the_old_screen_with_an_echo() -> None:
    s = Setup()
    old = moodboard()
    await s.seed(old, itinerary_screen())
    await s.act("scr_trip", "recall", target_screen_id="scr_mood")
    assert [m.type for m in s.wire.published] == ["stage.nav", "stage.push"]
    nav, push = s.wire.published
    assert (nav.action, nav.target_id, nav.echo) == ("recall", "scr_mood", "← Moodboard")
    assert push.screen == old
    assert s.store.active_id == "scr_mood"


async def test_recall_of_an_unknown_screen_is_an_error() -> None:
    s = Setup()
    await s.seed(itinerary_screen())
    await s.act("scr_trip", "recall", target_screen_id="scr_gone")
    await s.act("scr_trip", "recall")
    assert len(s.wire.of("error")) == 2 and s.wire.published == []
    assert s.store.active_id == "scr_trip"


async def test_switch_tab_patches_and_navigates() -> None:
    s = Setup()
    await s.seed(itinerary_screen())
    await s.act("scr_trip", "switch_tab", day_key="day_2")
    patch, nav = s.wire.published
    assert not patch.undoable
    assert ItineraryTimelinePayload.model_validate(patch.screen.payload).active_day == "day_2"
    assert (nav.action, nav.target_id, nav.echo) == ("switch_tab", "day_2", "→ Day 2")
    await s.act("scr_trip", "switch_tab", day_key="day_9")
    assert len(s.wire.of("error")) == 1


# --- reorder, fix, undo --------------------------------------------------------------------


async def test_reorder_rechecks_and_patches_with_changed_refs() -> None:
    s = Setup()
    await s.seed(itinerary_screen())
    await s.act("scr_trip", "reorder_slot", day_key="day_1", slot_id="s5", new_index=3)
    assert states(s.wire) == [("thinking", "Recalculating transit…"), ("idle", None)]
    assert s.itinerary.leg_times == [s.leg_time]
    [patch] = s.wire.of("stage.patch")
    assert patch.undoable
    assert patch.changed_refs == ["#4", "#5"]  # Kiyomizu-dera moved up; Lunch moved down
    payload = ItineraryTimelinePayload.model_validate(patch.screen.payload)
    assert [x.title for x in payload.days[0].slots][3:5] == ["Kiyomizu-dera", "Lunch"]
    [issue] = payload.issues
    assert (issue.slot_id, issue.suggested_start) == ("s4", "12:45")
    anchors = {a.entity_id: a.ref for a in patch.screen.anchors}
    assert anchors["s5"] == "#4" and anchors["s4"] == "#5" and anchors["t1"] == "#7"
    assert s.store.screens["scr_trip"] == patch.screen


async def test_reorder_validates_its_input() -> None:
    s = Setup()
    await s.seed(itinerary_screen())
    await s.act("scr_trip", "reorder_slot", day_key="day_1", slot_id="nope", new_index=1)
    await s.act("scr_trip", "reorder_slot", day_key="day_9", slot_id="s1", new_index=1)
    await s.act("scr_trip", "reorder_slot", day_key="day_1", slot_id="s1", new_index="1")
    await s.act("scr_trip", "reorder_slot", day_key="day_1", slot_id="s1", new_index=True)
    assert len(s.wire.of("error")) == 4 and s.wire.of("stage.patch") == []


async def test_apply_fix_uses_the_issues_suggested_start() -> None:
    s = Setup()
    await s.seed(itinerary_screen())
    await s.act("scr_trip", "reorder_slot", day_key="day_1", slot_id="s5", new_index=3)
    s.wire.clear()
    await s.act("scr_trip", "apply_fix", day_key="day_1", slot_id="s4")
    [patch] = s.wire.of("stage.patch")
    assert patch.undoable and patch.changed_refs == ["#5"]
    payload = ItineraryTimelinePayload.model_validate(patch.screen.payload)
    assert dict(slot_starts(patch.screen))["s4"] == "12:45"
    assert payload.issues == []
    await s.act("scr_trip", "apply_fix", day_key="day_1", slot_id="s4")  # nothing left to fix
    assert len(s.wire.of("error")) == 1


async def test_undo_after_reorder_restores_the_previous_slots() -> None:
    s = Setup()
    original = itinerary_screen()
    await s.seed(original)
    await s.act("scr_trip", "reorder_slot", day_key="day_1", slot_id="s5", new_index=3)
    assert slot_starts(s.store.screens["scr_trip"]) != slot_starts(original)
    s.wire.clear()
    await s.act("scr_trip", "undo")
    [patch] = s.wire.of("stage.patch")
    assert not patch.undoable
    assert patch.changed_refs == ["#4", "#5"]  # refs as they were in the restored version
    assert slot_starts(patch.screen) == slot_starts(original)
    assert patch.screen.payload == original.payload
    assert s.store.screens["scr_trip"].payload == original.payload
    await s.act("scr_trip", "undo")
    assert states(s.wire)[-1] == ("idle", "Nothing to undo")


async def test_undo_keeps_pin_state_and_open_tab() -> None:
    s = Setup()
    await s.seed(itinerary_screen())
    await s.act("scr_trip", "reorder_slot", day_key="day_1", slot_id="s5", new_index=3)
    await s.act("scr_trip", "pin")
    await s.act("scr_trip", "switch_tab", day_key="day_2")
    await s.act("scr_trip", "undo")
    restored = s.store.screens["scr_trip"]
    assert restored.pinned
    payload = ItineraryTimelinePayload.model_validate(restored.payload)
    assert payload.active_day == "day_2"
    assert [x.title for x in payload.days[0].slots][3] == "Lunch"


async def test_undo_with_nothing_recorded() -> None:
    s = Setup()
    await s.seed(moodboard())
    await s.act("scr_mood", "undo")
    assert states(s.wire) == [("idle", "Nothing to undo")]
    assert s.wire.of("stage.patch") == []


# --- overlays ------------------------------------------------------------------------------


async def test_confirm_saves_the_draft_once_and_closes_the_sheet() -> None:
    s = Setup()
    await s.seed(itinerary_screen())
    overlay_id = await s.controller.ops.offer_save("Kyoto March draft")
    assert overlay_id is not None and s.saver.calls == []
    await s.act("scr_trip", "confirm", overlay_id=overlay_id)
    await s.act("scr_trip", "confirm", overlay_id=overlay_id)  # a double tap
    assert [(c[1], len(c[2].days)) for c in s.saver.calls] == [("Kyoto March draft", 2)]
    sheets = s.wire.of("stage.overlay")
    assert sheets[0].open and not sheets[1].open
    assert s.speaker.spoken[-1][0] == "Saved Kyoto March draft."


async def test_cancel_does_not_save() -> None:
    s = Setup()
    await s.seed(itinerary_screen())
    overlay_id = await s.controller.ops.offer_save("Kyoto March draft")
    assert overlay_id is not None
    await s.act("scr_trip", "cancel", overlay_id=overlay_id)
    assert s.saver.calls == []
    assert not s.wire.of("stage.overlay")[-1].open
    await s.act("scr_trip", "confirm", overlay_id=overlay_id)  # too late: nothing to run
    assert s.saver.calls == []


async def test_a_failing_saver_reports_an_error() -> None:
    s = Setup()
    await s.seed(itinerary_screen())

    s.saver.fail = True
    overlay_id = await s.controller.ops.offer_save("Kyoto March draft")
    assert overlay_id is not None
    await s.act("scr_trip", "confirm", overlay_id=overlay_id)
    assert len(s.wire.of("error")) == 1
    assert not s.wire.of("stage.overlay")[-1].open


# --- bad input -----------------------------------------------------------------------------


async def test_unknown_screen_is_an_error_and_changes_nothing() -> None:
    s = Setup()
    for action in ("select_anchor", "pin", "dismiss", "undo", "reorder_slot", "switch_tab"):
        await s.act("scr_gone", action, "#1")
    assert len(s.wire.of("error")) == 6
    assert s.wire.published == [] and s.store.screens == {}


async def test_wrong_template_is_an_error_and_changes_nothing() -> None:
    s = Setup()
    await s.seed(moodboard())
    await s.act("scr_mood", "reorder_slot", day_key="day_1", slot_id="s1", new_index=0)
    await s.act("scr_mood", "apply_fix", day_key="day_1", slot_id="s1")
    await s.act("scr_mood", "switch_tab", day_key="day_1")
    assert len(s.wire.of("error")) == 3
    assert s.wire.published == [] and s.wire.of("voice.status") == []


async def test_close_cancels_the_running_turn() -> None:
    gate = asyncio.Event()
    s = Setup(brain=ScriptBrain(gate=gate))
    await s.controller.handle(TextTurnMsg(text="slow"))
    await settle()
    stops = s.speaker.stops
    await s.controller.close()
    assert s.brain.cancelled == ["slow"]
    assert s.speaker.stops == stops + 1


def test_feasibility_adapter_imports_lazily() -> None:
    FeasibilityItinerary()  # constructing must not require the feasibility module
