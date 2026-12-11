"""The Stage brain: lock-on before the model, fast paths, tools, the spoken limits, and the
whole six-beat storyboard through the offline router with no model at all."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

from langchain_core.messages import BaseMessage, ToolMessage

from nexus.unreleased.stage.brain import StageBrain, make_brain_factory, make_sources
from nexus.unreleased.stage.builders import Sources, trip_plan
from nexus.unreleased.stage.controller import FeasibilityItinerary, StageControllerImpl
from nexus.unreleased.stage.feasibility import check_trip
from nexus.unreleased.stage.intent import (
    detect_kind,
    find_recent,
    find_refs,
    lock_on,
    normalise_title,
    parse_fast,
    trim_spoken,
)
from nexus.unreleased.stage.ops import StageOps, new_screen
from nexus.unreleased.stage.router import parse_add, parse_time
from nexus.unreleased.stage.schemas import (
    ActionKind,
    ActionMsg,
    ItineraryTimelinePayload,
    StageScreen,
    TextTurnMsg,
    VoiceAnchor,
)
from nexus.unreleased.stage.voice import FILLER_PHRASES
from tests.fakes import ScriptedModel, call, say, scripted

from .stage_fakes import (
    USER,
    FakeSaver,
    FakeSpeaker,
    FakeStore,
    Wire,
    itinerary_screen,
    make_ops,
    moodboard,
    reader,
)

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


class Rig:
    """A brain, its ops and an in-memory stage."""

    def __init__(self, model: ScriptedModel | None = None) -> None:
        self.model = model
        self.speaker = FakeSpeaker()
        self.saver = FakeSaver()
        self.ops, self.store, self.wire = make_ops(speaker=self.speaker, trip_saver=self.saver)
        self.brain = StageBrain(model, make_sources(), None, clock=lambda: NOW)

    async def seed(self, *screens: StageScreen) -> None:
        for screen in screens:
            await self.store.save(USER, screen)

    async def say(self, text: str) -> list[str]:
        """Run one turn; the lines the agent said."""
        before = len(self.speaker.spoken)
        await self.brain.turn(text, self.ops, "turn_1")
        return [line for line, _ in self.speaker.spoken[before:]]

    def kinds(self) -> list[str]:
        return [m.type for m in self.wire.all]


def tool_results(messages: list[BaseMessage]) -> list[dict[str, Any]]:
    return [json.loads(str(m.content)) for m in messages if isinstance(m, ToolMessage)]


# --- Lock-on ------------------------------------------------------------------------------


async def test_lock_on_and_filler_come_before_the_first_model_call() -> None:
    seen: list[list[str]] = []
    rig: Rig

    def model_step(messages: list[BaseMessage]) -> Any:
        seen.append(rig.kinds())
        return say("Okazaki is calmer; which one should we open?")

    rig = Rig(scripted(model_step))
    await rig.seed(moodboard())
    await rig.say("Compare #1 and #2 for a basecamp: transit, crowds, walkable coffee.")

    assert seen == [["stage.target", "voice.transcript"]]
    target = rig.wire.of("stage.target")[0]
    assert target.anchors == ["#1", "#2"]
    assert target.status_pill == "Comparing #1 and #2…"
    assert rig.speaker.spoken[0][0] == "Comparing those two."
    assert "Comparing those two." in FILLER_PHRASES


def test_every_filler_is_a_cached_phrase() -> None:
    from nexus.unreleased.stage.intent import FILLERS

    assert set(FILLERS.values()) <= set(FILLER_PHRASES)


def test_refs_by_number_word_pair_label_and_this_one() -> None:
    anchors = moodboard().anchors
    pick = anchors[1]
    assert find_refs("compare #1 and #2", anchors, None) == ["#1", "#2"]
    assert find_refs("compare number two and number four", anchors, None) == ["#2", "#4"]
    assert find_refs("one and two please", anchors, None) == ["#1", "#2"]
    assert find_refs("compare the first two", anchors, None) == ["#1", "#2"]
    assert find_refs("what about Arashiyama?", anchors, None) == ["#3"]
    assert find_refs("open this one", anchors, pick) == ["#2"]
    assert find_refs("open that one", anchors, None) == []
    assert find_refs("compare #1 and #9", anchors, None) == ["#1"]


def test_intents_for_the_storyboard_lines() -> None:
    cases = [
        ("Plan 4 days in Kyoto in late March: quiet mornings.", None, "research"),
        ("Compare #1 and #2 for a basecamp.", "visual_moodboard", "compare"),
        ("Open this one: what's walkable before 8 am?", "side_by_side_comparison", "open"),
        ("Lock Okazaki in and sketch Day 1 with a rain backup.", "deep_dive_reader", "plan"),
        ("Move it before lunch and add a 90-minute reset at 3.", "itinerary_timeline", "edit"),
        ("Save this as my Kyoto March draft.", "itinerary_timeline", "save"),
    ]
    for text, template, kind in cases:
        assert detect_kind(text, template) == kind, text  # type: ignore[arg-type]
    assert detect_kind("hello there", None) is None
    assert lock_on("hello there", None, [], None) is None


def test_fast_path_parsing_and_titles() -> None:
    assert parse_fast("Undo that") is not None
    assert parse_fast("go back to the comparison") is not None
    day = parse_fast("Show day 2")
    assert day is not None and day.kind == "show_day" and day.arg == "2"
    assert parse_fast("show me recent screens") is not None
    save = parse_fast("Save this as my Kyoto March draft.")
    assert save is not None and save.kind == "save"
    assert normalise_title(save.arg or "") == "Kyoto March draft"
    assert normalise_title("my kyoto march draft") == "Kyoto March draft"
    assert parse_fast("Plan 4 days in Kyoto") is None
    assert parse_fast("compare #1 and #2") is None


def test_adds_and_times_are_parsed_like_a_person_says_them() -> None:
    add = parse_add("Move it before lunch and add a 90-minute reset at 3.")
    assert add is not None
    assert (add.title, add.start, add.duration_min, add.kind) == ("Reset", "15:00", 90, "reset")
    coffee = parse_add("add a 30 minute coffee break at 10:30 am")
    assert coffee is not None
    assert (coffee.start, coffee.duration_min, coffee.kind) == ("10:30", 30, "cafe")
    assert parse_add("add a reset") is None
    assert parse_time(9, 0, None) == "09:00"
    assert parse_time(3, 0, None) == "15:00"
    assert parse_time(12, 30, "pm") == "12:30"


def test_spoken_replies_are_trimmed_to_two_short_sentences() -> None:
    long = "**Okazaki** is calm. It has coffee. - And more. Also a third sentence here."
    assert trim_spoken(long) == "Okazaki is calm. It has coffee."
    words = " ".join(f"w{i}" for i in range(80))
    assert len(trim_spoken(words).split()) == 45
    assert trim_spoken("Opens at 7 a.m. daily. Then more. Then even more.") == (
        "Opens at 7 a.m. daily. Then more."
    )
    assert trim_spoken("") == ""


# --- The model and its tools --------------------------------------------------------------


async def test_show_areas_pushes_the_moodboard_and_the_reply_is_trimmed() -> None:
    model = scripted(
        call("show_areas", city="Kyoto", wants=["quiet mornings", "great coffee"]),
        say("Here are four areas.\n\n- Higashiyama\n- Okazaki\nWhich two fit? And a third line."),
    )
    rig = Rig(model)
    lines = await rig.say("Plan 4 days in Kyoto in late March: quiet mornings, great coffee.")

    push = rig.wire.of("stage.push")[0]
    assert push.screen.template == "visual_moodboard"
    assert [a.label for a in push.screen.anchors] == [
        "Higashiyama",
        "Okazaki",
        "Arashiyama",
        "Nakagyo",
    ]
    assert lines[0] == "Pulling up Kyoto now."
    assert lines[-1] == "Here are four areas. Higashiyama Okazaki Which two fit?"
    assert model.bound and "show_areas" in model.bound[0]
    system = str(model.seen[0][0].content)
    assert "<active_stage>" in system and "template: none" in system
    assert "2026-12-11" in system


async def test_compare_resolves_refs_on_the_server_and_pushes_the_comparison() -> None:
    model = scripted(call("compare_areas", refs=["#1", "two"], criteria=["transit"]), say("Done."))
    rig = Rig(model)
    await rig.seed(moodboard())
    await rig.say("Compare one and two")

    screen = rig.wire.of("stage.push")[0].screen
    assert screen.template == "side_by_side_comparison"
    assert [(a.ref, a.label) for a in screen.anchors] == [("#1", "Higashiyama"), ("#2", "Okazaki")]
    result = tool_results(model.seen[1])[0]
    assert result["areas"][1] == {"ref": "#2", "name": "Okazaki"}
    assert any(m["label"] == "Transit to Kyoto Station" for m in result["metrics"])
    assert "spoken" in result


async def test_an_unknown_ref_is_a_tool_error_the_model_can_fix() -> None:
    model = scripted(
        call("compare_areas", refs=["#1", "#9"]),
        call("compare_areas", refs=["#1", "#3"]),
        say("Compared."),
    )
    rig = Rig(model)
    await rig.seed(moodboard())
    await rig.say("compare one and nine")

    first = tool_results(model.seen[1])[0]
    assert "unknown ref '#9'" in first["error"] and "#3 Arashiyama" in first["error"]
    pushes = rig.wire.of("stage.push")
    assert len(pushes) == 1  # only the corrected call changed the stage
    assert [a.ref for a in pushes[0].screen.anchors] == ["#1", "#3"]


async def test_bad_arguments_and_unknown_tools_come_back_as_errors() -> None:
    model = scripted(
        call("compare_areas", refs=["#1"]),
        call("teleport"),
        say("Sorry, I could not."),
    )
    rig = Rig(model)
    await rig.seed(moodboard())
    await rig.say("compare")
    results = tool_results(model.seen[2])
    assert "invalid arguments for compare_areas" in results[0]["error"]
    assert "unknown tool" in results[1]["error"]
    assert rig.wire.of("stage.push") == []


async def test_open_area_uses_the_selected_anchor_then_drills_in() -> None:
    model = scripted(call("open_area", question="what's walkable before 8 am?"), say("Opened."))
    rig = Rig(model)
    comparison = moodboard("scr_cmp")
    await rig.seed(comparison)
    rig.ops.mark_selected("scr_cmp", comparison.anchors[1])
    await rig.say("Open this one: what's walkable before 8 am?")

    assert rig.wire.of("stage.target")[0].anchors == ["#2"]
    nav = rig.wire.of("stage.nav")[0]
    assert (nav.action, nav.target_id) == ("drill_in", "#2")
    screen = rig.wire.of("stage.push")[0].screen
    assert screen.template == "deep_dive_reader" and screen.title == "Okazaki"
    payload = screen.payload
    assert payload["pin_label"] == "Pin Okazaki as basecamp"
    assert [s["default_open"] for s in payload["sections"]] == [True, False, False, False]


async def test_open_area_without_a_selection_asks_for_one() -> None:
    model = scripted(call("open_area"), say("Which area should I open?"))
    rig = Rig(model)
    await rig.seed(moodboard())
    lines = await rig.say("open it")
    assert "nothing is selected" in tool_results(model.seen[1])[0]["error"]
    assert lines[-1] == "Which area should I open?"


async def test_plan_trip_needs_a_basecamp_then_pushes_a_checked_itinerary() -> None:
    model = scripted(
        call("plan_trip", days=4),
        say("Which area should be your basecamp?"),
        call("plan_trip", days=4, start_date="2027-03-20"),
        say("Ok."),
    )
    rig = Rig(model)
    await rig.seed(reader())
    lines = await rig.say("sketch day 1")
    assert "no basecamp" in tool_results(model.seen[1])[0]["error"]
    assert rig.wire.of("stage.push") == []
    assert lines[-1] == "Which area should be your basecamp?"

    rig.ops.basecamp = "Okazaki"
    await rig.say("sketch day 1")
    screen = rig.wire.of("stage.push")[0].screen
    assert screen.template == "itinerary_timeline"
    itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
    assert len(itinerary.days) == 4 and len(itinerary.days[0].slots) == 6
    assert itinerary.days[0].date == "2027-03-20"
    assert all(s.transit_to_next_min is not None for s in itinerary.days[0].slots[:-1])
    assert any(s.rain_swap for s in itinerary.days[0].slots)


async def test_edit_day_moves_adds_and_reports_the_conflict() -> None:
    model = scripted(
        call(
            "edit_day",
            move={"slot": "Kiyomizu-dera", "before": "lunch"},
            add={"title": "Reset", "start": "15:00", "duration_min": 90, "kind": "reset"},
        ),
        say("Moved it."),
    )
    rig = Rig(model)
    await rig.seed(await day_one_screen())
    await rig.say("move kiyomizu before lunch and add a reset at 3")

    patch = rig.wire.of("stage.patch")[0]
    assert patch.undoable is True
    itinerary = ItineraryTimelinePayload.model_validate(patch.screen.payload)
    day = itinerary.days[0]
    titles = [s.title for s in day.slots]
    assert titles.index("Kiyomizu-dera") < titles.index("Lunch near Okazaki")
    reset = day.slots[-1]
    assert (reset.title, reset.start, reset.duration_min, reset.kind) == (
        "Reset",
        "15:00",
        90,
        "reset",
    )
    assert reset.fixed_start is True
    day_issues = [i for i in itinerary.issues if i.day_key == "day_1"]
    assert [i.kind for i in day_issues] == ["transit_gap"]
    assert day_issues[0].suggested_start == "12:45"
    assert reset.anchor_ref in patch.changed_refs
    result = tool_results(model.seen[1])[0]
    assert result["issues"][0]["suggested_start"] == "12:45"
    assert [a.ref for a in patch.screen.anchors] == [s.anchor_ref for s in day.slots]


async def test_edit_day_remove_renumbers_and_an_unknown_stop_is_an_error() -> None:
    model = scripted(
        call("edit_day", remove="Nowhere"), call("edit_day", remove="#2"), say("Removed.")
    )
    rig = Rig(model)
    await rig.seed(await day_one_screen())
    await rig.say("drop the second stop")
    assert "no stop matches 'Nowhere'" in tool_results(model.seen[1])[0]["error"]
    patch = rig.wire.of("stage.patch")[0]
    day = ItineraryTimelinePayload.model_validate(patch.screen.payload).days[0]
    assert len(day.slots) == 5
    assert [s.anchor_ref for s in day.slots] == ["#1", "#2", "#3", "#4", "#5"]


async def test_navigate_tools_switch_day_open_the_stack_and_recall() -> None:
    model = scripted(
        call("navigate", action="switch_tab", target="Day 2"),
        call("navigate", action="open_stack"),
        call("navigate", action="recall", target="moodboard"),
        say("Done."),
    )
    rig = Rig(model)
    await rig.seed(moodboard(), await day_one_screen())
    await rig.say("tour")
    assert [(m.action, m.target_id) for m in rig.wire.of("stage.nav")] == [
        ("switch_tab", "day_2"),
        ("open_stack", None),
        ("recall", "scr_mood"),
    ]
    assert rig.wire.of("stage.patch")[0].undoable is False
    assert rig.wire.of("stage.push")[-1].screen.screen_id == "scr_mood"


async def test_save_draft_opens_the_confirm_sheet_and_confirming_saves() -> None:
    model = scripted(call("save_draft", title="my kyoto march draft"), say("Opened."))
    rig = Rig(model)
    await rig.seed(await day_one_screen())
    await rig.say("save it")
    overlay = rig.wire.of("stage.overlay")[0]
    assert overlay.open and "Kyoto March draft" in overlay.title
    assert rig.saver.calls == []
    await rig.ops.resolve_overlay(overlay.overlay_id, confirmed=True)
    assert [(title) for _, title, _ in rig.saver.calls] == ["Kyoto March draft"]


async def test_save_without_an_itinerary_is_a_tool_error() -> None:
    model = scripted(call("save_draft", title="x"), say("Nothing to save yet."))
    rig = Rig(model)
    await rig.seed(moodboard())
    await rig.say("save it")
    assert rig.wire.of("stage.overlay") == []
    assert tool_results(model.seen[1])[0]["error"].startswith("there is no itinerary")


async def test_a_model_that_keeps_calling_tools_is_stopped_after_four_rounds() -> None:
    steps = [call("navigate", action="open_stack") for _ in range(4)] + [say("Enough.")]
    model = scripted(*steps)
    rig = Rig(model)
    await rig.seed(moodboard())
    lines = await rig.say("loop")
    assert len(rig.wire.of("stage.nav")) == 4 and lines[-1] == "Enough."
    assert model.seen == [model.seen[0], *model.seen[1:]] and len(model.seen) == 5


async def test_an_empty_model_reply_falls_back_to_the_last_tools_spoken_line() -> None:
    model = scripted(call("show_areas"), say(""))
    rig = Rig(model)
    lines = await rig.say("kyoto please")
    assert lines[-1].startswith("Here are four Kyoto areas")


async def test_history_keeps_the_last_eight_turns() -> None:
    rig = Rig(scripted(*[say(f"Reply {i}.") for i in range(10)]))
    for i in range(10):
        await rig.say(f"hello {i}")
    model = rig.model
    assert model is not None
    seen = model.seen[-1]
    humans = [str(m.content) for m in seen if m.type == "human"]
    assert humans == [f"hello {i}" for i in range(1, 10)]  # 8 remembered turns and this one


# --- Fast paths (no model) ----------------------------------------------------------------


async def test_fast_paths_never_call_the_model() -> None:
    model = scripted()
    rig = Rig(model)
    await rig.seed(moodboard(), await day_one_screen())

    assert await rig.say("Show day 3") == ["Showing Day 3."]
    patch = rig.wire.of("stage.patch")[-1]
    assert ItineraryTimelinePayload.model_validate(patch.screen.payload).active_day == "day_3"
    assert rig.wire.of("stage.nav")[-1].echo == "→ Day 3"

    assert await rig.say("show me recent screens") == ["Here are your recent screens."]
    assert rig.wire.of("stage.nav")[-1].action == "open_stack"

    assert await rig.say("Go back to the moodboard") == ["Back to the moodboard."]
    assert rig.wire.of("stage.push")[-1].screen.screen_id == "scr_mood"
    assert rig.wire.of("stage.nav")[-1].action == "recall"

    assert model.seen == [] and rig.wire.of("stage.target") == []


async def test_undo_by_voice_restores_the_previous_version() -> None:
    rig = Rig(scripted())
    screen = await day_one_screen()
    await rig.seed(screen)
    edited = screen.model_copy(update={"title": "Edited"})
    await rig.ops.patch(edited, ["#1"], undoable=True)
    assert await rig.say("undo that") == ["Undone."]
    last = rig.wire.of("stage.patch")[-1]
    assert last.screen.title == screen.title and last.undoable is False
    assert await rig.say("undo") == ["There's nothing to undo."]


async def test_save_this_as_locks_on_then_opens_the_sheet_without_the_model() -> None:
    model = scripted()
    rig = Rig(model)
    await rig.seed(await day_one_screen())
    lines = await rig.say("Save this as my Kyoto March draft.")
    assert lines[0] == "Saving your draft."
    assert rig.kinds().index("stage.target") < rig.kinds().index("stage.overlay")
    assert "Kyoto March draft" in rig.wire.of("stage.overlay")[0].title
    assert model.seen == []


async def test_go_back_to_something_unknown_says_so() -> None:
    rig = Rig(scripted())
    await rig.seed(moodboard())
    assert await rig.say("go back to the comparison") == [
        "I don't have that screen in your recent ones."
    ]


def test_find_recent_prefers_the_newest_screen_of_that_kind() -> None:
    from nexus.unreleased.stage.schemas import StageSummary

    def summary(sid: str, template: Any, crumb: str, minute: int) -> StageSummary:
        return StageSummary(
            screen_id=sid,
            template=template,
            title=crumb,
            crumb=crumb,
            pinned=False,
            created_at=datetime(2026, 3, 1, 9, minute, tzinfo=UTC),
        )

    recent = [
        summary("m1", "visual_moodboard", "Moodboard", 1),
        summary("c1", "side_by_side_comparison", "Compare", 2),
        summary("m2", "visual_moodboard", "Moodboard", 3),
        summary("r1", "deep_dive_reader", "Okazaki", 4),
    ]
    assert find_recent(recent, "the comparison", "r1") is recent[1]
    assert find_recent(recent, "moodboard", "r1") is recent[2]
    assert find_recent(recent, "okazaki", None) is recent[3]
    assert find_recent(recent, "", "r1") is recent[2]
    assert find_recent(recent, "itinerary", None) is None


# --- No model, or a broken one: the offline router ----------------------------------------


class HangingModel(ScriptedModel):
    async def _agenerate(self, *args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(30)


async def test_a_failing_model_falls_back_to_the_router() -> None:
    rig = Rig(scripted(RuntimeError("model down")))
    lines = await rig.say("Plan 4 days in Kyoto in late March: quiet mornings, great coffee.")
    assert rig.wire.of("stage.push")[0].screen.template == "visual_moodboard"
    assert lines[0] == "Pulling up Kyoto now."
    assert "Which two fit" in lines[-1]


async def test_a_model_that_hangs_times_out_into_the_router() -> None:
    rig = Rig(HangingModel(script=[], seen=[], bound=[]))
    rig.brain = StageBrain(rig.model, make_sources(), None, clock=lambda: NOW, turn_budget_s=0.05)
    await rig.say("show me kyoto areas")
    assert rig.wire.of("stage.push")[0].screen.template == "visual_moodboard"


async def test_the_router_does_not_replay_tools_the_model_already_ran() -> None:
    rig = Rig(scripted(call("show_areas"), RuntimeError("boom")))
    lines = await rig.say("kyoto")
    assert len(rig.wire.of("stage.push")) == 1
    assert lines[-1].startswith("Here are four Kyoto areas")


async def test_nothing_understood_gets_a_polite_hint() -> None:
    rig = Rig(None)
    lines = await rig.say("what is the meaning of life")
    assert lines == [
        "Sorry, I didn't catch that. Try asking for Kyoto areas, a comparison, or Day 1."
    ]
    assert rig.wire.of("stage.target") == []


async def test_the_router_asks_for_a_basecamp_before_planning() -> None:
    rig = Rig(None)
    await rig.seed(moodboard())
    lines = await rig.say("sketch day 1 with a rain backup")
    assert lines[-1] == "Which area should be your basecamp? Open one and tap Pin."
    assert rig.wire.of("stage.push") == []


async def test_a_brain_per_user_keeps_its_history() -> None:
    factory = make_brain_factory(None, make_sources())
    assert factory(USER) is factory(USER)


# --- The storyboard, end to end, with no model --------------------------------------------


class Demo:
    """The controller and a model-less brain, driven like the browser would."""

    def __init__(self, model: ScriptedModel | None = None) -> None:
        self.store = FakeStore()
        self.wire = Wire()
        self.speaker = FakeSpeaker()
        self.saver = FakeSaver()
        self.model = model
        self.brain = StageBrain(model, make_sources(), None, clock=lambda: NOW)
        self.controller = StageControllerImpl(
            USER,
            self.store,
            self.wire.emit,
            self.wire.publish,
            itinerary=FeasibilityItinerary(),
            brain=self.brain,
            transcriber=_NoAudio(),
            trip_saver=self.saver,
            speaker=self.speaker,
        )

    async def say(self, text: str) -> None:
        await self.controller.handle(TextTurnMsg(text=text))
        await self.controller.wait_turn()

    async def active(self) -> StageScreen:
        screen = await self.store.active(USER)
        assert screen is not None
        return screen

    async def tap(self, action: ActionKind, anchor: str | None = None, **payload: Any) -> None:
        screen = await self.active()
        await self.controller.handle(
            ActionMsg(screen_id=screen.screen_id, action=action, anchor=anchor, payload=payload)
        )


class _NoAudio:
    async def transcribe(self, audio: bytes, mime: str) -> str:
        return ""


async def test_the_six_beat_storyboard_runs_end_to_end_with_no_model() -> None:
    await run_storyboard(Demo())


async def test_the_six_beat_storyboard_with_a_model_never_asks_it_to_lock_in_or_edit() -> None:
    model = scripted(
        call("show_areas", city="Kyoto", wants=["quiet mornings"]),
        say("Here are four areas. Which two fit best?"),
        call("compare_areas", refs=["#1", "#2"]),
        say("Okazaki is calmer."),
        call("open_area", ref="#2", question="walkable before 8 am"),
        say("Okazaki has early canal walks."),
    )
    demo = Demo(model)
    await run_storyboard(demo, model)
    assert model.script == []
    assert len(model.seen) == 6  # beats 4 and 5 and 6 never reached the model


async def run_storyboard(demo: "Demo", model: ScriptedModel | None = None) -> None:

    # 1. Research: a moodboard of four areas, and the agent asks which two fit.
    await demo.say(
        "Plan 4 days in Kyoto in late March: quiet mornings, great coffee, no tour-bus rush."
    )
    mood = await demo.active()
    assert mood.template == "visual_moodboard"
    assert [(a.ref, a.label) for a in mood.anchors] == [
        ("#1", "Higashiyama"),
        ("#2", "Okazaki"),
        ("#3", "Arashiyama"),
        ("#4", "Nakagyo"),
    ]
    assert "Which two" in demo.speaker.spoken[-1][0]

    # 2. Compare: #1 and #2 pulse at once, then the comparison replaces the moodboard.
    demo.wire.clear()
    await demo.say("Compare #1 and #2 for a basecamp: transit, crowds, walkable coffee.")
    kinds = [m.type for m in demo.wire.all]
    assert kinds.index("stage.target") < kinds.index("stage.push")
    target = demo.wire.of("stage.target")[0]
    assert target.anchors == ["#1", "#2"] and target.status_pill == "Comparing #1 and #2…"
    comparison = await demo.active()
    assert comparison.template == "side_by_side_comparison"
    assert (await demo.store.get(USER, mood.screen_id)) is not None  # still in Recent Screens

    # 3. Drill down: tap #2, "open this one".
    await demo.tap("select_anchor", "#2")
    demo.wire.clear()
    await demo.say("Open this one: what's walkable before 8 am?")
    assert demo.wire.of("stage.target")[0].anchors == ["#2"]
    assert demo.wire.of("stage.nav")[0].action == "drill_in"
    deep = await demo.active()
    assert deep.template == "deep_dive_reader" and deep.title == "Okazaki"

    # 4. Arrange: no tap on Pin; "lock Okazaki in and sketch Day 1" pins it and plans, no model.
    asked = len(model.seen) if model is not None else 0
    demo.wire.clear()
    await demo.say("Lock Okazaki in and sketch Day 1 with a rain backup.")
    assert (len(model.seen) if model is not None else 0) == asked
    assert demo.controller.ops.basecamp == "Okazaki"
    pinned = await demo.store.get(USER, deep.screen_id)
    assert pinned is not None and pinned.pinned and pinned.payload["pinned"] is True
    assert len(demo.wire.of("stage.push")) == 1  # the itinerary only: Okazaki is not re-opened
    trip = await demo.active()
    assert trip.template == "itinerary_timeline"
    itinerary = ItineraryTimelinePayload.model_validate(trip.payload)
    day = itinerary.days[0]
    assert len(itinerary.days) == 4 and len(day.slots) == 6
    assert any(s.rain_swap for s in day.slots) and day.slots[0].transit_to_next_min is not None
    assert [i for i in itinerary.issues if i.day_key == "day_1"] == []
    assert demo.speaker.spoken[-1][0].startswith("Drafted 4 days from Okazaki")

    # 5. Co-edit, one patch: Kiyomizu-dera before lunch, the amber fix, the fixed 3 pm reset.
    demo.wire.clear()
    asked = len(model.seen) if model is not None else 0
    await demo.say("Move Kiyomizu-dera before lunch and add a 90-minute reset at 3.")
    assert (len(model.seen) if model is not None else 0) == asked
    assert len(demo.wire.of("stage.patch")) == 1
    patch = demo.wire.of("stage.patch")[0]
    assert patch.undoable is True
    edited = ItineraryTimelinePayload.model_validate(patch.screen.payload)
    titles = [s.title for s in edited.days[0].slots]
    assert titles.index("Kiyomizu-dera") < titles.index("Lunch near Okazaki")
    day_issues = [i for i in edited.issues if i.day_key == "day_1"]
    assert [(i.kind, i.suggested_start) for i in day_issues] == [("transit_gap", "12:45")]
    reset = edited.days[0].slots[-1]
    assert (reset.title, reset.start, reset.duration_min) == ("Reset", "15:00", 90)
    assert reset.fixed_start is True

    # Voice navigation: the comparison comes back with no refetch, then Day 2 and the stack.
    await demo.say("Go back to the comparison")
    assert (await demo.active()).screen_id == comparison.screen_id
    await demo.say("go back to the itinerary")
    await demo.say("Show day 2")
    assert (
        ItineraryTimelinePayload.model_validate((await demo.active()).payload).active_day == "day_2"
    )
    await demo.say("Show recent screens")
    assert demo.wire.of("stage.nav")[-1].action == "open_stack"
    await demo.say("show day 1")

    # 6. Commit: the confirm sheet opens; confirming saves the draft.
    demo.wire.clear()
    await demo.say("Save this as my Kyoto March draft.")
    overlay = demo.wire.of("stage.overlay")[0]
    assert overlay.open and "Kyoto March draft" in overlay.title
    assert demo.saver.calls == []
    await demo.controller.handle(
        ActionMsg(
            screen_id=(await demo.active()).screen_id,
            action="confirm",
            payload={"overlay_id": overlay.overlay_id},
        )
    )
    assert [title for _, title, _ in demo.saver.calls] == ["Kyoto March draft"]
    assert demo.wire.of("error") == []


async def test_after_a_drag_the_spoken_move_is_a_no_op_but_the_reset_still_lands() -> None:
    demo = Demo()
    screen = await day_one_screen()
    await demo.store.save(USER, screen)
    itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
    slots = itinerary.days[0].slots
    kiyomizu = next(s for s in slots if s.title == "Kiyomizu-dera")
    lunch_index = next(i for i, s in enumerate(slots) if s.kind == "meal")
    await demo.tap("reorder_slot", day_key="day_1", slot_id=kiyomizu.slot_id, new_index=lunch_index)
    dragged = ItineraryTimelinePayload.model_validate((await demo.active()).payload)
    assert [i.suggested_start for i in dragged.issues if i.day_key == "day_1"] == ["12:45"]

    await demo.say("Move it before lunch and add a 90-minute reset at 3.")
    after = ItineraryTimelinePayload.model_validate((await demo.active()).payload)
    day = after.days[0]
    assert [s.title for s in day.slots][-1] == "Reset" and day.slots[-1].start == "15:00"
    assert [i.suggested_start for i in after.issues if i.day_key == "day_1"] == ["12:45"]
    assert demo.wire.of("error") == []


async def day_one_screen() -> StageScreen:
    """A real Okazaki itinerary (4 days, 6 stops on Day 1), checked."""
    built = await trip_plan(Sources(user_id=USER), "okazaki", 4, None, True)
    checked = await check_trip(ItineraryTimelinePayload.model_validate(built.payload), None)
    return new_screen(
        built.template,
        built.title,
        built.glasses_chip,
        built.crumb,
        built.anchors,
        checked.model_dump(mode="json"),
    )


_ = (itinerary_screen, reader, VoiceAnchor, StageOps)
