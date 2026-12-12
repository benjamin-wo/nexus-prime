from datetime import date

import pytest

from nexus.domain.errors import InvalidInput
from nexus.unreleased.stage.schemas import ItineraryDay, ItinerarySlot, ItineraryTimelinePayload
from nexus.unreleased.stage.trip_saver import (
    TripSaveError,
    UowTripSaver,
    itinerary_notes,
    late_march,
    trip_dates,
)

from .stage_fakes import USER


def day(n: int, when: str | None = None) -> ItineraryDay:
    slots = [
        ItinerarySlot(
            slot_id=f"d{n}s{i}",
            anchor_ref=f"#{i}",
            start=f"0{7 + i}:30",
            duration_min=45,
            title=title,
            kind="sight",
        )
        for i, title in enumerate(("Nanzen-ji", "Keage Incline"), start=1)
    ]
    return ItineraryDay(key=f"day_{n}", label=f"Day {n} · Okazaki", date=when, slots=slots)


def test_late_march_is_the_next_one_not_yet_past() -> None:
    assert late_march(date(2026, 12, 11)) == date(2027, 3, 20)
    assert late_march(date(2026, 3, 1)) == date(2026, 3, 20)
    assert late_march(date(2026, 3, 20)) == date(2026, 3, 20)
    assert late_march(date(2026, 3, 21)) == date(2027, 3, 20)


def test_dates_come_from_the_itinerary_else_the_next_late_march() -> None:
    today = date(2026, 12, 11)
    dated = [day(1, "2027-03-21"), day(2, "2027-03-22"), day(3, "2027-03-23")]
    assert trip_dates(dated, today) == (date(2027, 3, 21), date(2027, 3, 23))
    undated = [day(1), day(2), day(3), day(4)]
    assert trip_dates(undated, today) == (date(2027, 3, 20), date(2027, 3, 23))
    partly = [day(1, "2027-03-21"), day(2)]
    assert trip_dates(partly, today) == (date(2027, 3, 20), date(2027, 3, 21))


def test_the_notes_are_a_plain_day_by_day_list() -> None:
    itinerary = ItineraryTimelinePayload(city="Kyoto", days=[day(1), day(2)], active_day="day_1")
    assert itinerary_notes("Kyoto March draft", itinerary) == (
        "Kyoto March draft\n\nDay 1 · Okazaki\n08:30 Nanzen-ji\n09:30 Keage Incline"
        "\n\nDay 2 · Okazaki\n08:30 Nanzen-ji\n09:30 Keage Incline"
    )


async def test_an_empty_draft_is_refused_with_a_clear_error() -> None:
    saver = UowTripSaver(lambda: pytest.fail("no database needed"))
    empty = ItineraryTimelinePayload(city="Kyoto", days=[], active_day="day_1")
    with pytest.raises(TripSaveError, match="nothing in this draft"):
        await saver.save_draft(USER, "x", empty)


async def test_a_database_error_becomes_a_trip_save_error() -> None:
    def broken() -> None:
        raise InvalidInput("keep at most 50 trips")

    saver = UowTripSaver(broken)  # type: ignore[arg-type]
    itinerary = ItineraryTimelinePayload(city="Kyoto", days=[day(1)], active_day="day_1")
    with pytest.raises(TripSaveError, match="Couldn't save the draft"):
        await saver.save_draft(USER, "x", itinerary)


async def test_an_unexpected_error_is_logged_and_never_shown() -> None:
    def broken() -> None:
        raise RuntimeError("relation trips: connection to 10.0.0.5 refused")

    saver = UowTripSaver(broken)  # type: ignore[arg-type]
    itinerary = ItineraryTimelinePayload(city="Kyoto", days=[day(1)], active_day="day_1")
    with pytest.raises(TripSaveError) as raised:
        await saver.save_draft(USER, "x", itinerary)
    assert "10.0.0.5" not in str(raised.value)
    assert "try again" in str(raised.value)
