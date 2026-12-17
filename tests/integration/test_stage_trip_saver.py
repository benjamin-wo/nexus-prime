from datetime import UTC, datetime

from nexus.application import trips as trip_cases
from nexus.unreleased.stage.builders import Sources, trip_plan
from nexus.unreleased.stage.schemas import ItineraryTimelinePayload
from nexus.unreleased.stage.trip_saver import UowTripSaver

from .conftest import UowFactory, make_user

NOW = datetime(2026, 12, 11, 9, 0, tzinfo=UTC)


async def test_a_draft_becomes_a_real_trip_with_the_itinerary_in_its_notes(
    uow: UowFactory,
) -> None:
    user_id = await make_user(uow, 4242, currency="SGD")
    built = await trip_plan(Sources(user_id=user_id), "okazaki", 4, None, True)
    itinerary = ItineraryTimelinePayload.model_validate(built.payload)

    saver = UowTripSaver(uow, clock=lambda: NOW)
    name = await saver.save_draft(user_id, "Kyoto March draft", itinerary)

    assert name == "Kyoto"
    trips = await trip_cases.list_trips(uow(), user_id)
    assert len(trips) == 1
    trip = trips[0]
    assert (trip.destination, trip.currency) == ("Kyoto", "SGD")
    assert (trip.start.isoformat(), trip.end.isoformat()) == ("2027-03-20", "2027-03-23")
    assert trip.notes is not None
    assert trip.notes.startswith("Kyoto March draft\n\nDay 1")
    assert "Kiyomizu-dera" in trip.notes
