"""Pinning the basecamp by voice: "lock Okazaki in" works with no model and no tap on Pin."""

import pytest

from nexus.unreleased.stage.intent import PinIntent, parse_pin
from nexus.unreleased.stage.schemas import ItineraryTimelinePayload
from tests.fakes import call, say, scripted

from .stage_fakes import itinerary_screen, moodboard, reader
from .test_stage_brain import Rig, tool_results


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "Lock Okazaki in and sketch Day 1 with a rain backup.",
            PinIntent(area="okazaki", plan=True, rain_backup=True),
        ),
        ("lock it in", PinIntent(area=None, plan=False, rain_backup=False)),
        ("Pin Okazaki as basecamp", PinIntent(area="okazaki", plan=False, rain_backup=False)),
        ("make Nakagyo the basecamp", PinIntent(area="nakagyo", plan=False, rain_backup=False)),
        ("use this as base and plan the days", PinIntent(area=None, plan=True, rain_backup=False)),
    ],
)
def test_pin_phrases(text: str, expected: PinIntent) -> None:
    assert parse_pin(text) == expected


@pytest.mark.parametrize(
    "text",
    ["Save this as my Kyoto March draft.", "Unpin it", "compare #1 and #2", "Sketch Day 1"],
)
def test_other_phrases_are_not_pins(text: str) -> None:
    assert parse_pin(text) is None


async def test_lock_in_pins_the_active_reader_and_plans_with_no_model() -> None:
    rig = Rig(None)
    await rig.seed(reader())
    lines = await rig.say("Lock Okazaki in and sketch Day 1 with a rain backup.")

    assert rig.ops.basecamp == "Okazaki"
    assert lines[0] == "Sketching Day 1."
    assert lines[-1].startswith("Drafted 4 days from Okazaki")
    pushes = rig.wire.of("stage.push")
    assert [p.screen.template for p in pushes] == ["itinerary_timeline"]
    day = ItineraryTimelinePayload.model_validate(pushes[0].screen.payload).days[0]
    assert len(day.slots) == 6 and any(s.rain_swap for s in day.slots)
    toggled = rig.wire.of("stage.patch")[0].screen
    assert toggled.template == "deep_dive_reader" and toggled.payload["pinned"] is True


async def test_rain_backup_follows_the_words() -> None:
    rig = Rig(None)
    await rig.seed(reader())
    await rig.say("Lock Okazaki in and plan the days")
    itinerary = ItineraryTimelinePayload.model_validate(rig.wire.of("stage.push")[0].screen.payload)
    assert not any(s.rain_swap for d in itinerary.days for s in d.slots)


async def test_lock_it_in_alone_pins_without_planning() -> None:
    rig = Rig(None)
    await rig.seed(reader())
    lines = await rig.say("lock it in")
    assert rig.ops.basecamp == "Okazaki"
    assert rig.wire.of("stage.push") == []
    assert lines[-1].startswith("Okazaki is your basecamp")


async def test_a_named_area_is_pinned_without_a_reader_and_none_asks() -> None:
    rig = Rig(None)
    await rig.seed(moodboard())
    assert (await rig.say("lock it in"))[-1].startswith("Which area")
    assert rig.ops.basecamp is None
    await rig.say("make Nakagyo the basecamp")
    assert rig.ops.basecamp == "Nakagyo"


async def test_a_selected_area_is_the_fallback() -> None:
    rig = Rig(None)
    board = moodboard()
    board = board.model_copy(
        update={
            "anchors": [
                a.model_copy(update={"entity_id": a.label.casefold()}) for a in board.anchors
            ]
        }
    )
    await rig.seed(board)
    rig.ops.mark_selected(board.screen_id, board.anchors[1])
    await rig.say("pin this one")
    assert rig.ops.basecamp == "Okazaki"


async def test_the_model_path_pins_through_plan_trips_basecamp_argument() -> None:
    model = scripted(call("plan_trip", basecamp="Okazaki", days=4), say("Drafted it."))
    rig = Rig(model)
    await rig.seed(reader())
    await rig.say("start the sketch from Okazaki")
    assert "error" not in tool_results(model.seen[1])[0]
    assert rig.ops.basecamp == "Okazaki"
    assert rig.wire.of("stage.push")[0].screen.template == "itinerary_timeline"
    assert rig.wire.of("stage.patch")[0].screen.payload["pinned"] is True


async def test_save_finds_the_itinerary_in_recent_screens_when_it_is_not_active() -> None:
    rig = Rig(None)
    await rig.seed(itinerary_screen("scr_trip"), moodboard())  # the moodboard is active
    await rig.say("Save this as my Kyoto March draft.")
    overlay = rig.wire.of("stage.overlay")[0]
    assert overlay.open and "Kyoto March draft" in overlay.title
    assert (await rig.ops.active()).template == "visual_moodboard"  # type: ignore[union-attr]


async def test_save_without_any_itinerary_says_so() -> None:
    rig = Rig(None)
    await rig.seed(moodboard())
    lines = await rig.say("Save this as my Kyoto March draft.")
    assert rig.wire.of("stage.overlay") == []
    assert any("no itinerary" in line.lower() for line in lines)
