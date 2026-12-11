"""A real trip as a ``travel.itinerary`` payload: days from its dates, slots from its entries."""

from datetime import timedelta
from uuid import UUID

from nexus.unreleased.stage.schemas import ItineraryTimelinePayload, validate_payload
from nexus.unreleased.stage.trip_itinerary import entry_of_slot, itinerary_from_trip, slot_id

from .trip_fakes import END, START, busan, flight, hotel, make_trip, plan


def test_days_come_from_the_trips_dates_and_day_labels() -> None:
    trip, bookings = busan()
    payload = itinerary_from_trip(trip, bookings)

    assert payload.city == "Busan, Korea"
    assert payload.source_trip == str(trip.id)
    assert [(d.key, d.label, d.date) for d in payload.days] == [
        ("day_1", "Day 1 · Arrival", "2027-03-12"),
        ("day_2", "Day 2", "2027-03-13"),
        ("day_3", "Day 3", "2027-03-14"),
    ]
    assert payload.active_day == "day_1"
    assert validate_payload("itinerary_timeline", payload.model_dump(mode="json"))


def test_a_day_runs_in_the_order_the_trip_page_shows_with_real_times() -> None:
    trip, bookings = busan()
    day = itinerary_from_trip(trip, bookings).days[0]

    # domain.itinerary: a plan with no time first, then by time; the check-in at 15:00.
    assert [(s.anchor_ref, s.start, s.title, s.kind) for s in day.slots] == [
        ("#1", "09:00", "Gamcheon Culture Village", "sight"),
        ("#2", "10:00", "Haeundae Beach", "walk"),
        ("#3", "12:30", "Jagalchi Market lunch", "meal"),
        ("#4", "15:00", "Check in: Seaside Inn", "stay"),
    ]
    gamcheon, haeundae, lunch, inn = day.slots
    assert haeundae.duration_min == 90  # its own 10:00 to 11:30
    assert lunch.duration_min == 60  # a meal's usual hour: no end was given
    assert inn.duration_min == 30
    # A time the entry has is pinned; one it does not have is left for the check to flow.
    assert [s.fixed_start for s in day.slots] == [False, True, True, True]
    assert lunch.place_id == "ChIJjagalchi1"
    assert gamcheon.place_id is None


def test_plans_the_user_put_in_order_keep_it_and_untimed_ones_follow_the_clock() -> None:
    trip = make_trip()
    bookings = [
        plan(trip, "Walk the old town", START, order=0, made=1),
        plan(trip, "Tea", START, order=1, made=2),
        plan(trip, "Museum", START, "13:00", ends="14:30", order=2),
    ]
    slots = itinerary_from_trip(trip, bookings).days[0].slots

    assert [s.title for s in slots] == ["Walk the old town", "Tea", "Museum"]
    assert [s.start for s in slots] == ["09:00", "10:00", "13:00"]
    assert [s.fixed_start for s in slots] == [False, False, True]


def test_slot_ids_are_stable_and_name_the_entry_they_came_from() -> None:
    trip, bookings = busan()
    first = itinerary_from_trip(trip, bookings)
    again = itinerary_from_trip(trip, bookings)

    ids = [s.slot_id for d in first.days for s in d.slots]
    assert len(ids) == len(set(ids)) == 6
    assert ids == [s.slot_id for d in again.days for s in d.slots]
    assert {entry_of_slot(i) for i in ids} == {b.id for b in bookings}
    assert entry_of_slot("day_1_add_ab12cd") is None
    assert slot_id(UUID(int=7)) == f"b_{UUID(int=7)}"


def test_a_transport_day_shows_the_flight_where_it_leaves_and_where_it_lands() -> None:
    trip = make_trip()
    night = flight(trip, "ZZ12", "Singapore", "Busan", "2027-03-11T23:10", "2027-03-12T07:05")
    out = flight(trip, "ZZ13", "Busan", "Singapore", "2027-03-14T18:00", "2027-03-14T23:15")
    inn = hotel(trip, "Seaside Inn", START, END)
    payload = itinerary_from_trip(trip, [night, out, inn, plan(trip, "Beach", START, "10:00")])

    # The overnight flight leaves the day before the trip: that day is on the timeline too.
    assert [d.key for d in payload.days] == ["extra_20270311", "day_1", "day_2", "day_3"]
    leaves = payload.days[0].slots[0]
    assert (leaves.kind, leaves.start, leaves.fixed_start) == ("flight", "23:10", True)
    assert leaves.slot_id == slot_id(night.id, START - timedelta(days=1))
    assert leaves.duration_min == 49  # to the end of the day: it lands on the next

    lands, beach, check_in = payload.days[1].slots
    assert (lands.title, lands.start, lands.kind) == (
        "Arrive: ZZ12 Singapore → Busan",
        "07:05",
        "flight",
    )
    assert lands.slot_id == slot_id(night.id, START)
    assert [beach.start, check_in.start] == ["10:00", "15:00"]
    assert entry_of_slot(leaves.slot_id) == entry_of_slot(lands.slot_id) == night.id

    home = payload.days[3].slots[0]
    assert (home.start, home.duration_min) == ("18:00", 5 * 60 + 15)


def test_places_to_visit_with_no_day_are_not_on_the_timeline() -> None:
    trip = make_trip()
    payload = itinerary_from_trip(trip, [plan(trip, "Someday", None)])

    assert all(not d.slots for d in payload.days)


def test_a_trip_with_nothing_planned_still_has_its_days() -> None:
    payload = itinerary_from_trip(make_trip(), [])
    assert len(payload.days) == 3
    assert isinstance(payload, ItineraryTimelinePayload)


def test_untimed_plans_ahead_of_an_early_entry_are_fitted_to_end_before_it() -> None:
    trip = make_trip()
    early = flight(trip, "ZZ12", "Singapore", "Busan", "2027-03-12T06:00", "2027-03-12T08:30")
    walk = plan(trip, "Gamcheon walk", START)
    slots = itinerary_from_trip(trip, [early, walk]).days[0].slots

    # No invented clash: the untimed walk is not set at 09:00, after a flight that leaves at 06:00.
    assert [(s.title, s.start, s.fixed_start) for s in slots] == [
        ("Gamcheon walk", "05:00", False),
        ("ZZ12 Singapore → Busan", "06:00", True),
    ]
