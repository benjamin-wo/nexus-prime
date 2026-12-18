import pytest
from pydantic import ValidationError

from nexus.unreleased.stage.ops import InMemoryTripSaver, new_screen, parse_ref
from nexus.unreleased.stage.schemas import (
    OverlayMsg,
    PatchMsg,
    PushMsg,
    TargetMsg,
    TranscriptMsg,
    VisualMoodboardPayload,
    VoiceAnchor,
    VoiceStatusMsg,
)
from nexus.unreleased.stage.undo import UndoLog

from .stage_fakes import (
    USER,
    FakeSaver,
    FakeSpeaker,
    itinerary_screen,
    make_ops,
    moodboard,
)


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


# --- UndoLog ------------------------------------------------------------------------------


def test_undo_log_keeps_last_five_newest_first() -> None:
    log = UndoLog()
    for i in range(7):
        log.record(moodboard().model_copy(update={"title": f"v{i}"}))
    titles = []
    while (screen := log.pop("scr_mood")) is not None:
        titles.append(screen.title)
    assert titles == ["v6", "v5", "v4", "v3", "v2"]
    assert log.pop("scr_mood") is None


def test_undo_log_is_per_screen() -> None:
    log = UndoLog()
    log.record(moodboard("a"))
    assert log.pop("b") is None
    assert log.pop("a") is not None


# --- resolve ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "ref",
    ["#2", "2", "two", "number two", "Number 2", " #2 ", "Okazaki", "okazaki", "the Okazaki one"],
)
async def test_resolve_variants(ref: str) -> None:
    ops, store, _ = make_ops()
    await store.save(USER, moodboard())
    anchor = await ops.resolve(ref)
    assert anchor is not None
    assert (anchor.ref, anchor.label, anchor.entity_id) == ("#2", "Okazaki", "area_2")


@pytest.mark.parametrize("ref", ["#9", "nine", "Gion", "", "zero", "#"])
async def test_resolve_unknown_is_none(ref: str) -> None:
    ops, store, _ = make_ops()
    await store.save(USER, moodboard())
    assert await ops.resolve(ref) is None


async def test_resolve_without_active_screen_and_with_explicit_screen() -> None:
    ops, _, _ = make_ops()
    assert await ops.resolve("#1") is None
    anchor = await ops.resolve("arashiyama", moodboard())
    assert anchor is not None and anchor.ref == "#3"


def test_parse_ref() -> None:
    assert parse_ref("#4") == 4
    assert parse_ref("number three") == 3
    assert parse_ref("second") == 2
    assert parse_ref("Okazaki") is None


# --- selected -----------------------------------------------------------------------------


async def test_selected_expires_after_60_seconds() -> None:
    clock = Clock()
    ops, store, _ = make_ops(clock=clock)
    screen = moodboard()
    await store.save(USER, screen)
    anchor = screen.anchors[1]
    ops.mark_selected(screen.screen_id, anchor)
    clock.now += 59
    assert await ops.selected() == anchor
    clock.now += 2
    assert await ops.selected() is None


async def test_selected_requires_same_active_screen() -> None:
    ops, store, _ = make_ops()
    screen = moodboard()
    await store.save(USER, screen)
    ops.mark_selected(screen.screen_id, screen.anchors[0])
    await store.save(USER, itinerary_screen())
    assert await ops.selected() is None


# --- push / patch / target ----------------------------------------------------------------


async def test_push_assigns_ids_validates_and_publishes() -> None:
    ops, store, wire = make_ops()
    screen = new_screen(
        "visual_moodboard",
        "Kyoto",
        "x" * 80,
        "Moodboard",
        [VoiceAnchor(ref="#1", entity_type="area", entity_id="a", label="Higashiyama")],
        moodboard().payload,
    )
    assert screen.screen_id.startswith("scr_") and len(screen.screen_id) == 16
    assert len(screen.glasses_chip) == 48
    blank = screen.model_copy(update={"screen_id": ""})
    pushed = await ops.push(blank)
    assert pushed.screen_id.startswith("scr_")
    assert store.active_id == pushed.screen_id
    [msg] = wire.of("stage.push")
    assert isinstance(msg, PushMsg) and msg.screen.screen_id == pushed.screen_id
    assert wire.emitted == []  # published to all sockets, not just this one


async def test_push_rejects_a_bad_payload_and_changes_nothing() -> None:
    ops, store, wire = make_ops()
    bad = moodboard().model_copy(update={"payload": {"items": [{"nope": 1}]}})
    with pytest.raises(ValidationError):
        await ops.push(bad)
    assert store.screens == {} and wire.all == []


async def test_patch_records_undo_only_when_undoable() -> None:
    ops, store, wire = make_ops()
    original = moodboard()
    await store.save(USER, original)
    changed = original.model_copy(update={"title": "Kyoto, quieter"})
    await ops.patch(changed, ["#1"])
    assert ops.undo.pop("scr_mood") == original
    await ops.patch(changed.model_copy(update={"title": "again"}), [], undoable=False)
    assert ops.undo.pop("scr_mood") is None
    first, second = wire.of("stage.patch")
    assert isinstance(first, PatchMsg) and first.undoable and first.changed_refs == ["#1"]
    assert isinstance(second, PatchMsg) and not second.undoable
    assert store.screens["scr_mood"].title == "again"


async def test_patch_of_a_background_screen_keeps_the_active_one() -> None:
    ops, store, _ = make_ops()
    await store.save(USER, moodboard())
    await store.save(USER, itinerary_screen())
    await ops.patch(moodboard().model_copy(update={"title": "T"}), [], undoable=False)
    assert store.active_id == "scr_trip"


async def test_target_resolves_refs_and_drops_unknown() -> None:
    ops, store, wire = make_ops()
    await store.save(USER, moodboard())
    await ops.target(["#1", "two", "Okazaki", "#9"], pill="Comparing")
    [msg] = wire.of("stage.target")
    assert isinstance(msg, TargetMsg)
    assert (msg.screen_id, msg.anchors, msg.status_pill) == ("scr_mood", ["#1", "#2"], "Comparing")


async def test_target_without_a_screen_or_matches_is_silent() -> None:
    ops, store, wire = make_ops()
    await ops.target(["#1"])
    await store.save(USER, moodboard())
    await ops.target(["#9"])
    assert wire.all == []


async def test_nav_defaults_to_the_active_screen() -> None:
    ops, store, wire = make_ops()
    await store.save(USER, moodboard())
    await ops.nav("open_stack")
    [msg] = wire.of("stage.nav")
    assert msg.screen_id == "scr_mood" and msg.action == "open_stack"


async def test_recall_pushes_the_stored_screen() -> None:
    ops, store, wire = make_ops()
    old = moodboard()
    await store.save(USER, old)
    await store.save(USER, itinerary_screen())
    assert await ops.recall("scr_mood") == old
    assert store.active_id == "scr_mood"
    assert [m.type for m in wire.all] == ["stage.nav", "stage.push"]
    assert wire.of("stage.nav")[0].echo == "← Moodboard"
    assert await ops.recall("scr_missing") is None


# --- this socket only ---------------------------------------------------------------------


async def test_status_transcript_say_go_to_this_socket_only() -> None:
    speaker = FakeSpeaker()
    ops, _, wire = make_ops(speaker=speaker)
    ops.turn_id = "turn_1"
    await ops.status("thinking", "Working")
    await ops.transcript("user", "hi")
    await ops.say("Hello")
    assert wire.published == []
    kinds = [type(m) for m in wire.emitted]
    assert kinds == [VoiceStatusMsg, TranscriptMsg, TranscriptMsg]
    assert wire.emitted[2].role == "agent"
    assert speaker.spoken == [("Hello", "turn_1")]
    await ops.stop_speaking()
    assert speaker.stops == 1


async def test_say_without_a_speaker_is_just_a_transcript() -> None:
    ops, _, wire = make_ops()
    await ops.say("Quiet")
    assert len(wire.of("voice.transcript")) == 1


# --- overlays -----------------------------------------------------------------------------


async def test_overlay_confirm_runs_callback_once_and_closes() -> None:
    ops, _, wire = make_ops()
    calls: list[int] = []

    async def go() -> None:
        calls.append(1)

    overlay_id = await ops.overlay("Save?", "summary", ["a"], "Save", go)
    assert ops.has_pending_overlay(overlay_id)
    assert await ops.resolve_overlay(overlay_id, confirmed=True)
    assert await ops.resolve_overlay(overlay_id, confirmed=True) is False
    assert calls == [1]
    opened, closed, closed_again = wire.of("stage.overlay")
    assert isinstance(opened, OverlayMsg) and opened.open and opened.confirm_label == "Save"
    assert not closed.open and not closed_again.open


async def test_overlay_cancel_skips_callback() -> None:
    ops, _, wire = make_ops()
    calls: list[int] = []

    async def go() -> None:
        calls.append(1)

    overlay_id = await ops.overlay("Save?", on_confirm=go)
    await ops.resolve_overlay(overlay_id, confirmed=False)
    assert calls == [] and not wire.of("stage.overlay")[-1].open


async def test_offer_save_summarises_the_itinerary_and_saves_on_confirm() -> None:
    saver = FakeSaver()
    speaker = FakeSpeaker()
    ops, store, wire = make_ops(trip_saver=saver, speaker=speaker)
    await store.save(USER, itinerary_screen())
    overlay_id = await ops.offer_save("Kyoto March draft")
    assert overlay_id is not None
    [opened] = wire.of("stage.overlay")
    assert opened.summary == "2 days, 8 stops in Kyoto"
    assert "Day 1 · Okazaki & Higashiyama: 6 stops" in opened.lines
    assert "08:00  Nanzen-ji" in opened.lines and "12:00  Lunch" in opened.lines
    assert saver.calls == []  # nothing is written until confirm
    await ops.resolve_overlay(overlay_id, confirmed=True)
    assert [(c[0], c[1]) for c in saver.calls] == [(USER, "Kyoto March draft")]
    assert speaker.spoken[-1][0] == "Saved Kyoto March draft."


async def test_offer_save_without_an_itinerary_says_so() -> None:
    ops, store, wire = make_ops()
    await store.save(USER, moodboard())
    assert await ops.offer_save("x") is None
    assert wire.of("stage.overlay") == []
    assert "no itinerary" in wire.of("voice.transcript")[0].text


async def test_in_memory_saver_records() -> None:
    saver = InMemoryTripSaver()
    screen = itinerary_screen()
    from nexus.unreleased.stage.schemas import ItineraryTimelinePayload

    label = await saver.save_draft(
        USER, "t", ItineraryTimelinePayload.model_validate(screen.payload)
    )
    assert label == "draft_1" and len(saver.saved) == 1


def test_moodboard_fixture_is_valid() -> None:
    assert len(VisualMoodboardPayload.model_validate(moodboard().payload).items) == 4
