"""The Stage on the user's own trips: opening one by voice or text with no model call, pointing
at stops on the server, edits with undo and the feasibility check, and the confirm sheet."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

from langchain_core.messages import BaseMessage, ToolMessage

from nexus.domain.ledger import UserId
from nexus.unreleased.stage.brain import StageBrain, make_sources
from nexus.unreleased.stage.controller import (
    FeasibilityItinerary,
    NoTranscriber,
    StageControllerImpl,
)
from nexus.unreleased.stage.intent import find_refs, lock_on, parse_fast
from nexus.unreleased.stage.schemas import (
    ActionMsg,
    ItineraryTimelinePayload,
    StageScreen,
    TextTurnMsg,
)
from tests.fakes import ScriptedModel, call, say, scripted

from .stage_fakes import USER, FakeSaver, FakeSpeaker, FakeStore, Wire
from .trip_fakes import FakeTrips, busan, make_trip

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


class Stage:
    """A real controller and brain over an in-memory store and trips source."""

    def __init__(self, trips: FakeTrips | None, model: ScriptedModel | None = None) -> None:
        self.model = model if model is not None else scripted()
        self.trips = trips
        self.store, self.wire = FakeStore(), Wire()
        self.speaker, self.saver = FakeSpeaker(), FakeSaver()
        self.controller = StageControllerImpl(
            USER,
            self.store,
            self.wire.emit,
            self.wire.publish,
            itinerary=FeasibilityItinerary(),
            brain=StageBrain(self.model, make_sources(trips=trips), None, clock=lambda: NOW),
            transcriber=NoTranscriber(),
            trip_saver=self.saver,
            speaker=self.speaker,
        )

    async def say(self, text: str) -> list[str]:
        before = len(self.speaker.spoken)
        await self.controller.handle(TextTurnMsg(text=text))
        await self.controller.wait_turn()
        return [line for line, _ in self.speaker.spoken[before:]]

    async def act(self, screen_id: str, action: Any, **payload: Any) -> None:
        await self.controller.handle(ActionMsg(screen_id=screen_id, action=action, payload=payload))

    async def open_busan(self) -> StageScreen:
        await self.say("open my Busan trip")
        screen = await self.store.active(USER)
        assert screen is not None
        return screen

    async def itinerary(self) -> ItineraryTimelinePayload:
        screen = await self.store.active(USER)
        assert screen is not None
        return ItineraryTimelinePayload.model_validate(screen.payload)


def two_trips() -> FakeTrips:
    return FakeTrips(
        busan(),
        (
            make_trip(
                "Lisbon, Portugal",
                start=datetime(2027, 6, 1).date(),
                end=datetime(2027, 6, 5).date(),
            ),
            [],
        ),
    )


def tool_results(messages: list[BaseMessage]) -> list[dict[str, Any]]:
    import json

    return [json.loads(str(m.content)) for m in messages if isinstance(m, ToolMessage)]


# --- Opening a trip: fast paths, no model -------------------------------------------------


def test_the_trip_phrases_are_fast_paths() -> None:
    for text in ("show my trips", "What trips do I have?", "list my trips"):
        fast = parse_fast(text)
        assert fast is not None and fast.kind == "trips", text
    for text, arg in (
        ("open my Busan trip", "Busan"),
        ("Show my Busan itinerary.", "Busan"),
        ("open my trip to Lisbon", "Lisbon"),
        ("open trip 2", "2"),
        ("open my next trip", "next"),
    ):
        fast = parse_fast(text)
        assert fast is not None and fast.kind == "open_trip" and fast.arg == arg, text
    day = parse_fast("what's on day 3")
    assert day is not None and day.kind == "show_day" and day.arg == "3"
    assert parse_fast("show my itinerary") is None  # no trip named: left to the planner
    assert parse_fast("plan 4 days in Kyoto") is None


async def test_show_my_trips_lists_them_with_no_model_call() -> None:
    stage = Stage(two_trips())
    lines = await stage.say("show my trips")

    assert lines == ["You have 2 trips: Busan, Korea and Lisbon, Portugal. Say which to open."]
    assert stage.model.seen == []
    assert await stage.store.active(USER) is None  # listing changes no screen


async def test_with_no_trips_it_says_so_plainly() -> None:
    stage = Stage(FakeTrips())

    assert await stage.say("show my trips") == [
        "You don't have any trips yet. Say plan a trip to Kyoto to start a new one."
    ]
    assert (await stage.say("open my Busan trip"))[0].startswith("You don't have any trips yet")
    assert stage.model.seen == []
    assert stage.wire.of("stage.push") == []


async def test_open_my_trip_builds_the_screen_from_the_real_entries() -> None:
    stage = Stage(two_trips())
    lines = await stage.say("open my busan trip")

    assert lines == ["Here's Busan, Korea: 3 days, 6 stops."]
    assert stage.model.seen == []
    [push] = stage.wire.of("stage.push")
    screen = push.screen
    assert (screen.template, screen.kind) == ("itinerary_timeline", "travel.itinerary")
    assert screen.title == "Busan, Korea · 3 days"
    itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
    day = itinerary.days[0]
    assert [s.title for s in day.slots] == [
        "Gamcheon Culture Village",
        "Haeundae Beach",
        "Jagalchi Market lunch",
        "Check in: Seaside Inn",
    ]
    # The check ran on open: real times are kept, and each hop has a travel mode.
    assert [s.start for s in day.slots] == ["09:00", "10:00", "12:30", "15:00"]
    assert day.slots[0].transit_mode is not None
    assert [(a.ref, a.label) for a in screen.anchors] == [
        (s.anchor_ref, s.title) for s in day.slots
    ]
    assert stage.trips is not None
    assert {kind for kind, _ in stage.trips.calls} == {"list", "itinerary"}


async def test_trips_open_by_number_and_by_a_name_that_matches_one() -> None:
    stage = Stage(two_trips())
    await stage.say("open trip 2")
    assert (await stage.store.active(USER)).title.startswith("Lisbon")  # type: ignore[union-attr]
    await stage.say("show my busan itinerary")
    assert (await stage.store.active(USER)).title.startswith("Busan")  # type: ignore[union-attr]


async def test_a_trip_that_is_not_the_users_is_not_found() -> None:
    stranger = make_trip("Oslo, Norway", user=UserId(uuid4()))
    stage = Stage(FakeTrips(busan(), (stranger, [])))
    lines = await stage.say("open my oslo trip")

    assert lines == ["I don't see a trip to oslo. You have Busan, Korea."]
    assert stage.wire.of("stage.push") == []


async def test_without_a_trips_source_the_phrase_goes_to_the_planner() -> None:
    stage = Stage(None)
    lines = await stage.say("show my kyoto itinerary")

    assert lines[-1] == "Which area should be your basecamp? Open one and tap Pin."


# --- The model's tool ---------------------------------------------------------------------


async def test_open_trip_itinerary_tool_gets_names_never_ids_and_unknown_trips_are_errors() -> None:
    model = scripted(
        call("open_trip_itinerary", trip="Atlantis"),
        call("open_trip_itinerary", trip="busan"),
        say("Here's your Busan trip."),
    )
    stage = Stage(two_trips(), model)
    await stage.say("could you pull up the korea one for me")

    first, second = tool_results(model.seen[1])[0], tool_results(model.seen[2])[1]
    assert "no trip matches 'Atlantis'" in first["error"]
    assert "1 Busan, Korea" in first["error"] and "2 Lisbon, Portugal" in first["error"]
    assert second["shown"] == "itinerary" and second["trip"] == "Busan, Korea"

    assert stage.trips is not None
    ids = {str(t.id) for t, _ in stage.trips.trips}
    prompt = " ".join(str(m.content) for m in model.seen[0])
    assert "<trips>" in prompt and "1 Busan, Korea" in prompt
    everything = " ".join(str(m.content) for seen in model.seen for m in seen)
    assert not any(i in everything for i in ids)
    assert "open_trip_itinerary" in model.bound[0]


# --- Anchors, resolved on the server before any model call -------------------------------


async def test_ordinals_names_and_meal_words_light_up_the_stop_before_the_model_runs() -> None:
    seen: list[list[str]] = []
    stage: Stage

    def model_step(messages: list[BaseMessage]) -> Any:
        seen.append([m.type for m in stage.wire.all])
        return say("It's a market stop.")

    stage = Stage(two_trips(), scripted(*[model_step] * 4))
    await stage.open_busan()
    stage.wire.clear()

    for text, ref in (
        ("what's the second stop like", "#2"),
        ("how long do we have at lunch", "#3"),
        ("tell me about Haeundae", "#2"),
        ("is the last one worth it", "#4"),
    ):
        stage.wire.clear()
        await stage.say(text)
        [target] = stage.wire.of("stage.target")
        assert target.anchors == [ref], text
        assert "stage.target" in seen[-1], text  # lit before the model was asked
    assert len(stage.model.seen) == 4


async def test_refs_resolve_by_ordinal_part_of_a_name_and_meal() -> None:
    day = busan()[1]
    assert day  # the entries exist; the payload below is what is on screen
    from .trip_fakes import busan_payload

    screen_day = busan_payload().days[0]
    from nexus.unreleased.stage.schemas import VoiceAnchor

    anchors = [
        VoiceAnchor(ref=s.anchor_ref, entity_type="slot", entity_id=s.slot_id, label=s.title)
        for s in screen_day.slots
    ]
    meals = [a for a, s in zip(anchors, screen_day.slots, strict=True) if s.kind == "meal"]
    assert find_refs("the second stop", anchors, None) == ["#2"]
    assert find_refs("stop 3", anchors, None) == ["#3"]
    assert find_refs("the last stop", anchors, None) == ["#4"]
    assert find_refs("Haeundae", anchors, None) == ["#2"]
    assert find_refs("Gamcheon then lunch", anchors, None, meals) == ["#1", "#3"]
    assert find_refs("nothing here", anchors, None) == []
    pointing = lock_on("the third stop?", "itinerary_timeline", anchors, None, meals)
    assert pointing is not None and pointing.kind == "point" and pointing.filler == ""
    assert lock_on("the third stop?", "visual_moodboard", anchors, None) is None


async def test_day_n_switches_the_day_and_its_stops_become_the_anchors() -> None:
    stage = Stage(two_trips())
    await stage.open_busan()
    stage.wire.clear()

    assert await stage.say("day 2") == ["Showing Day 2."]
    [nav] = stage.wire.of("stage.nav")
    assert (nav.action, nav.target_id, nav.echo) == ("switch_tab", "day_2", "→ Day 2")
    screen = await stage.store.active(USER)
    assert screen is not None
    assert [(a.ref, a.label) for a in screen.anchors] == [
        ("#1", "Taejongdae Park"),
        ("#2", "BIFF Square snacks"),
    ]
    assert stage.model.seen == []
    stage.wire.clear()
    await stage.say("the second stop?")
    assert stage.wire.of("stage.target")[0].anchors == ["#2"]


async def test_an_unknown_ref_from_the_model_is_a_tool_error_it_can_fix() -> None:
    model = scripted(
        call("edit_day", remove="#9"),
        call("edit_day", move={"slot": "Gamcheon", "after": "lunch"}),
        say("Moved."),
    )
    stage = Stage(two_trips(), model)
    await stage.open_busan()
    await stage.say("sort out my morning please")

    error = tool_results(model.seen[1])[0]["error"]
    assert "no stop matches '#9'" in error and "#3 Jagalchi Market lunch" in error
    titles = [s.title for s in (await stage.itinerary()).days[0].slots]
    assert titles.index("Gamcheon Culture Village") == titles.index("Jagalchi Market lunch") + 1


# --- Edits on the screen: patch, undo, check; the trip is never written ------------------


async def test_edit_fix_and_undo_change_the_screen_only_and_the_check_runs_each_time() -> None:
    trips = two_trips()
    before = [(t, list(b)) for t, b in trips.trips]
    stage = Stage(trips)
    screen = await stage.open_busan()
    opened = await stage.itinerary()
    assert opened.issues == []
    lunch = next(s for s in opened.days[0].slots if s.kind == "meal")

    # Edit: a reset at 12:00 runs into the 12:30 lunch; the check says so.
    await stage.say("add a 90-minute reset at 12:00")
    [patch] = stage.wire.of("stage.patch")
    assert patch.undoable and patch.screen.screen_id == screen.screen_id
    edited = ItineraryTimelinePayload.model_validate(patch.screen.payload)
    assert edited.source_trip == opened.source_trip
    assert [i.slot_id for i in edited.issues] == [lunch.slot_id]
    assert edited.issues[0].kind == "overlap" and edited.issues[0].suggested_start == "13:45"
    assert "Heads up" in stage.speaker.spoken[-1][0]
    assert any(s.title == "Reset" and s.start == "12:00" for s in edited.days[0].slots)

    # One-tap fix: the lunch moves to the suggested time, the issue is gone, and it checks again.
    await stage.act(screen.screen_id, "apply_fix", day_key="day_1", slot_id=lunch.slot_id)
    fixed = await stage.itinerary()
    assert fixed.issues == []
    assert next(s for s in fixed.days[0].slots if s.slot_id == lunch.slot_id).start == "13:45"

    # Undo (spoken, then the chip): back through the fix, then the edit.
    await stage.say("undo")
    assert [i.slot_id for i in (await stage.itinerary()).issues] == [lunch.slot_id]
    await stage.act(screen.screen_id, "undo")
    back = await stage.itinerary()
    assert back == opened

    # Nothing was written to the trip: only reads reached the source, and it is as it was.
    assert stage.trips is not None
    assert {kind for kind, _ in stage.trips.calls} <= {"list", "itinerary"}
    assert [(t, list(b)) for t, b in stage.trips.trips] == before


async def test_a_drag_reorders_a_real_day_like_a_demo_day() -> None:
    stage = Stage(two_trips())
    screen = await stage.open_busan()
    opened = await stage.itinerary()
    moving = opened.days[0].slots[0]

    await stage.act(
        screen.screen_id, "reorder_slot", day_key="day_1", slot_id=moving.slot_id, new_index=2
    )

    [patch] = stage.wire.of("stage.patch")
    assert patch.undoable
    day = ItineraryTimelinePayload.model_validate(patch.screen.payload).days[0]
    assert [s.slot_id for s in day.slots][2] == moving.slot_id
    assert [s.anchor_ref for s in day.slots] == ["#1", "#2", "#3", "#4"]


# --- The confirm sheet --------------------------------------------------------------------


async def test_saving_opens_the_sheet_and_hands_the_screen_over_as_a_new_trip() -> None:
    stage = Stage(two_trips())
    screen = await stage.open_busan()
    await stage.say("remove the second stop")  # a draft edit, so the save has something new

    lines = await stage.say("save it")
    assert lines[-1] == (
        "I've opened the save sheet for Busan, Korea (Stage plan). Confirm to save it."
    )
    [overlay] = [m for m in stage.wire.of("stage.overlay") if m.open]
    assert overlay.title == "Save “Busan, Korea (Stage plan)”?"
    assert overlay.lines[0] == "Saved as a new trip. Your Busan, Korea trip stays as it is."
    assert stage.saver.calls == []  # nothing is saved until the user confirms

    await stage.act(screen.screen_id, "confirm", overlay_id=overlay.overlay_id)
    [(user, title, itinerary)] = stage.saver.calls
    assert (user, title) == (USER, "Busan, Korea (Stage plan)")
    assert itinerary.source_trip == (await stage.itinerary()).source_trip
    assert "Haeundae Beach" not in [s.title for s in itinerary.days[0].slots]
    assert "Saved Busan, Korea (Stage plan)." in stage.speaker.spoken[-1][0]


async def test_a_title_the_user_gives_is_kept() -> None:
    stage = Stage(two_trips())
    await stage.open_busan()
    await stage.say("save this as my Busan March plan")
    [overlay] = [m for m in stage.wire.of("stage.overlay") if m.open]
    assert overlay.title == "Save “Busan March plan”?"


# --- Pointing alone is answered on the server; anything more still reaches the model ------


async def test_edits_that_name_a_stop_by_place_still_reach_the_model_with_the_stop_lit() -> None:
    for text, ref in (
        ("drop the second stop", "#2"),
        ("lose lunch", "#3"),
        ("move the second stop to 3pm", "#2"),
    ):
        stage = Stage(two_trips(), scripted(say("On it.")))
        await stage.open_busan()
        stage.wire.clear()

        await stage.say(text)

        assert len(stage.model.seen) == 1, text  # the model was asked
        [target] = stage.wire.of("stage.target")
        assert target.anchors == [ref], text  # and the stop lit up first
        assert stage.wire.of("stage.patch") == [], text  # nothing was guessed for it


async def test_pure_pointing_lights_the_stop_and_answers_without_the_model() -> None:
    for text, ref, spoken in (
        ("what's the second stop", "#2", "Haeundae Beach is at 10:00 for 90 minutes."),
        ("lunch", "#3", "Jagalchi Market lunch is at 12:30 for 60 minutes."),
        ("#2?", "#2", "Haeundae Beach is at 10:00 for 90 minutes."),
        ("which is Gamcheon, please", "#1", "Gamcheon Culture Village is at 09:00 for 60 minutes."),
    ):
        stage = Stage(two_trips())
        await stage.open_busan()
        stage.wire.clear()

        lines = await stage.say(text)

        assert stage.model.seen == [], text
        assert stage.wire.of("stage.target")[0].anchors == [ref], text
        assert lines == [spoken], text
        assert stage.wire.of("stage.patch") == [], text
