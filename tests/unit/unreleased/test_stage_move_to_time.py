"""Moving a stop to a time the user names: it starts exactly then, in its place in the day."""

import pytest

from nexus.unreleased.stage.router import parse_move_at
from nexus.unreleased.stage.schemas import ItineraryTimelinePayload
from tests.fakes import call, say, scripted

from .test_stage_brain import Rig, day_one_screen, tool_results


def _edited(rig: Rig) -> ItineraryTimelinePayload:
    patch = rig.wire.of("stage.patch")[-1]
    assert patch.undoable is True
    return ItineraryTimelinePayload.model_validate(patch.screen.payload)


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("move the old town walk to 4pm", ("the old town walk", "16:00", True)),
        ("Move the walk to 4:15 p.m. please", ("the walk", "16:15", True)),
        ("push the sunset back to 19:30", ("the sunset", "19:30", True)),
        ("shift lunch to noon", ("lunch", "12:00", True)),
        ("move lunch to 1", ("lunch", "13:00", True)),
        ("move the walk to 4pm and add a 30 minute coffee at 5", ("the walk", "16:00", True)),
        # Understood, but something would have to be guessed: the model decides.
        ("move dinner to 8", ("dinner", "08:00", False)),
        ("move the walk to 4pm tomorrow", ("the walk", "16:00", False)),
        ("move the walk to 4pm and move lunch to 2pm", ("the walk", "16:00", False)),
        ("move lunch before the walk and push the sunset to 7pm", ("the sunset", "19:00", False)),
        ("add a 30 minute coffee at 3 and move the walk to 4pm", ("the walk", "16:00", False)),
    ],
)
def test_a_move_to_a_time_is_read(said: str, expected: tuple[str, str, bool]) -> None:
    assert parse_move_at(said) == expected


@pytest.mark.parametrize(
    "said",
    [
        "move the walk before lunch",
        "move the walk to day 2",
        "move it to 2 hours later",
        "move the walk to 25:00",
        "move the walk to the morning",
    ],
)
def test_other_moves_are_not_times(said: str) -> None:
    assert parse_move_at(said) is None


async def test_a_spoken_time_is_exact_and_needs_no_model() -> None:
    model = scripted()
    rig = Rig(model)
    await rig.seed(await day_one_screen())
    await rig.say("move Kiyomizu-dera to 5:20pm")
    assert model.seen == []
    slots = _edited(rig).days[0].slots
    moved = next(s for s in slots if s.title == "Kiyomizu-dera")
    assert (moved.start, moved.fixed_start) == ("17:20", True)
    assert [s.start for s in slots] == sorted(s.start for s in slots)
    assert [s.anchor_ref for s in slots] == [f"#{i}" for i in range(1, len(slots) + 1)]


async def test_the_model_moves_a_stop_to_a_time_and_a_clash_is_reported() -> None:
    model = scripted(
        call("edit_day", move={"slot": "Kiyomizu-dera", "at": "12:10"}), say("Moved it.")
    )
    rig = Rig(model)
    await rig.seed(await day_one_screen())
    await rig.say("could Kiyomizu be around ten past twelve")
    itinerary = _edited(rig)
    slots = itinerary.days[0].slots
    assert next(s for s in slots if s.title == "Kiyomizu-dera").start == "12:10"
    assert [i.kind for i in itinerary.issues if i.day_key == "day_1"]
    assert "moved Kiyomizu-dera to 12:10" in tool_results(model.seen[1])[0]["changes"]


async def test_a_time_and_a_stop_together_or_a_bad_time_change_nothing() -> None:
    model = scripted(
        call("edit_day", move={"slot": "Kiyomizu-dera", "at": "16:00", "after": "lunch"}),
        call("edit_day", move={"slot": "Kiyomizu-dera", "at": "4pm"}),
        call("edit_day", move={"slot": "Kiyomizu-dera"}),
        say("What time?"),
    )
    rig = Rig(model)
    await rig.seed(await day_one_screen())
    await rig.say("sort Kiyomizu out")
    assert rig.wire.of("stage.patch") == []
    assert "not both" in tool_results(model.seen[1])[0]["error"]


async def test_a_booked_journey_keeps_its_time() -> None:
    screen = await day_one_screen()
    payload = ItineraryTimelinePayload.model_validate(screen.payload)
    slots = payload.days[0].slots
    slots[0] = slots[0].model_copy(update={"kind": "train", "title": "Train to Nara"})
    rig = Rig(scripted())
    await rig.seed(screen.model_copy(update={"payload": payload.model_dump(mode="json")}))
    await rig.say("move the train to Nara to 4pm")
    assert rig.wire.of("stage.patch") == []
