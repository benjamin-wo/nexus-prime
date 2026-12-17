"""Unit tests for Stage Kyoto fixtures and template payload builders."""

import asyncio
import re
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from nexus.application.ideas import Idea, IdeaFinder, Ideas
from nexus.application.places import Places, PlacesError
from nexus.application.routes import Leg, Routes, RoutesError
from nexus.domain.ledger import UserId
from nexus.domain.places import Place, PlacePhoto, Point, metres_between
from nexus.domain.routes import Mode
from nexus.domain.travel_research import Source
from nexus.unreleased.stage.builders import (
    Built,
    Sources,
    area_reader,
    areas_moodboard,
    compare_areas,
    day_plan,
    find_area,
    trip_plan,
)
from nexus.unreleased.stage.fixtures import AREAS, PLACES, SOURCE_LABEL
from nexus.unreleased.stage.schemas import StageScreen, validate_payload

USER_ID = UserId(UUID("00000000-0000-0000-0000-000000000042"))


def _assert_built_contract(built: Built) -> None:
    """Every Built validates against its template schema, keeps chip <= 48 and spoken concise."""
    validated = validate_payload(built.template, built.payload)
    assert validated == built.payload
    assert len(built.glasses_chip) <= 48
    assert built.crumb
    assert built.title
    words = built.spoken.split()
    assert len(words) <= 45, f"spoken too long ({len(words)} words): {built.spoken}"
    sentences = [s for s in re.split(r"[.!?]+", built.spoken) if s.strip()]
    assert len(sentences) <= 2, f"too many sentences ({len(sentences)}): {built.spoken}"
    # Verify StageScreen itself accepts these fields.
    screen = StageScreen(
        screen_id="scr_test",
        template=built.template,
        title=built.title,
        glasses_chip=built.glasses_chip,
        crumb=built.crumb,
        anchors=built.anchors,
        payload=built.payload,
        created_at=datetime(2026, 3, 20, 9, 0, tzinfo=UTC),
    )
    assert screen.template == built.template


class FakePlaces:
    def __init__(self, results: dict[str, list[Place]]) -> None:
        self._results = results
        self.queries: list[str] = []

    async def search(self, user_id: UserId, query: str) -> list[Place]:
        assert user_id == USER_ID
        self.queries.append(query)
        for key, places in self._results.items():
            if key.casefold() in query.casefold():
                return places
        return []


class RaisingPlaces:
    async def search(self, user_id: UserId, query: str) -> list[Place]:
        raise PlacesError("boom")


class SlowPlaces:
    def __init__(self, delay_s: float) -> None:
        self._delay_s = delay_s

    async def search(self, user_id: UserId, query: str) -> list[Place]:
        await asyncio.sleep(self._delay_s)
        return [Place(id="ChIJshould_never_arrive", name=query)]


class FakeRoutes:
    def __init__(self, legs: dict[str, Leg | None]) -> None:
        self._legs = legs

    async def leg(self, user_id: UserId, origin: str, destination: str, mode: Mode) -> Leg | None:
        assert user_id == USER_ID
        assert mode is Mode.TRANSIT
        return self._legs.get(origin)


class RaisingRoutes:
    async def leg(self, user_id: UserId, origin: str, destination: str, mode: Mode) -> Leg | None:
        raise RoutesError("no route service")


class FakeIdeas:
    def __init__(self, items: list[Idea]) -> None:
        self._items = items

    async def find(self, user_id: UserId, destination: str, what: str) -> Ideas:
        assert user_id == USER_ID
        return Ideas(query=what, destination=destination, ideas=self._items, sources=[])


class SlowIdeas:
    async def find(self, user_id: UserId, destination: str, what: str) -> Ideas:
        await asyncio.sleep(0.5)
        return Ideas(query=what, destination=destination, ideas=[], sources=[])


def test_real_service_types_match_sources_protocols() -> None:
    """Static typing check: real Places, Routes, IdeaFinder are accepted by Sources."""
    places: Places | None = None
    routes: Routes | None = None
    ideas: IdeaFinder | None = None
    src = Sources(user_id=USER_ID, places=places, routes=routes, ideas=ideas)
    assert src.timeout_s == 2.5


def test_fixtures_integrity() -> None:
    assert len(AREAS) == 4
    assert [a.id for a in AREAS] == ["higashiyama", "okazaki", "arashiyama", "nakagyo"]
    assert len(PLACES) >= 16
    for area in AREAS:
        assert 34.9 <= area.lat <= 35.1
        assert 135.6 <= area.lng <= 135.9
        assert 3 <= len(area.walkable_before_8) <= 5
        assert 3 <= len(area.coffee_spots) <= 5
        centre = Point(area.lat, area.lng)
        for spot in area.coffee_spots:
            assert metres_between(centre, Point(spot.lat, spot.lng)) <= 800.0
    for place in PLACES:
        assert 34.9 <= place.lat <= 35.1
        assert 135.6 <= place.lng <= 135.9
        assert place.visit_min >= 5
        if place.opening is not None:
            assert re.fullmatch(r"\d{2}:\d{2}-\d{2}:\d{2}", place.opening)


async def test_areas_moodboard_fixtures_and_wants() -> None:
    src = Sources(user_id=USER_ID)
    built = await areas_moodboard(
        src,
        city="Kyoto",
        wants=["quiet mornings", "great coffee", "no tour-bus rush"],
    )
    _assert_built_contract(built)

    assert built.template == "visual_moodboard"
    assert built.crumb == "Moodboard"
    assert built.payload["layout"] == "2x2"
    items = built.payload["items"]
    assert len(items) == 4
    assert [item["anchor_ref"] for item in items] == ["#1", "#2", "#3", "#4"]
    assert [item["title"] for item in items] == [
        "Higashiyama",
        "Okazaki",
        "Arashiyama",
        "Nakagyo",
    ]
    assert all(item["image_url"] is None for item in items)
    assert all("coffee" in item["subtitle"].casefold() for item in items)
    assert [(a.ref, a.entity_type, a.entity_id) for a in built.anchors] == [
        ("#1", "area", "higashiyama"),
        ("#2", "area", "okazaki"),
        ("#3", "area", "arashiyama"),
        ("#4", "area", "nakagyo"),
    ]
    assert "?" in built.spoken


async def test_areas_moodboard_uses_live_place_photo_url() -> None:
    places = FakePlaces(
        {
            "heian shrine": [
                Place(
                    id="ChIJokazaki12345",
                    name="Heian Shrine",
                    location=Point(35.0136, 135.7834),
                    photo=PlacePhoto(name="places/x/photos/y", author="Jane Doe", author_url=None),
                )
            ]
        }
    )
    built = await areas_moodboard(Sources(user_id=USER_ID, places=places), "Kyoto", [])
    _assert_built_contract(built)
    by_title = {item["title"]: item for item in built.payload["items"]}
    assert by_title["Okazaki"]["image_url"] == "/api/travel/places/ChIJokazaki12345/photo"
    assert by_title["Okazaki"]["place_id"] == "ChIJokazaki12345"
    assert by_title["Okazaki"]["attribution"] == "Jane Doe"
    assert by_title["Higashiyama"]["image_url"] is None


async def test_area_images_come_from_a_landmark_and_only_when_it_has_a_photo() -> None:
    photo = PlacePhoto(name="places/x/photos/y", author=None, author_url=None)
    places = FakePlaces(
        {
            "kiyomizu-dera": [Place(id="pid_kiyomizu", name="Kiyomizu-dera", photo=photo)],
            "heian shrine": [Place(id="pid_heian", name="Heian Shrine")],  # no photo
            "bamboo grove": [Place(id="pid_bamboo", name="Bamboo Grove", photo=photo)],
            "nishiki market": [Place(id="pid_nishiki", name="Nishiki Market", photo=photo)],
        }
    )
    src = Sources(user_id=USER_ID, places=places)
    built = await areas_moodboard(src, "Kyoto", [])
    by_title = {item["title"]: item for item in built.payload["items"]}
    assert by_title["Higashiyama"]["image_url"] == "/api/travel/places/pid_kiyomizu/photo"
    assert by_title["Arashiyama"]["image_url"] == "/api/travel/places/pid_bamboo/photo"
    assert by_title["Nakagyo"]["image_url"] == "/api/travel/places/pid_nishiki/photo"
    # The landmark has no photo (the photo endpoint would 404): the UI's placeholder is deliberate.
    assert by_title["Okazaki"]["image_url"] is None
    assert places.queries.count("Heian Shrine, Kyoto") == 1
    assert not any(q.startswith("Okazaki") for q in places.queries)

    reader = await area_reader(src, "okazaki", None)
    assert reader.payload["image_url"] is None
    reader = await area_reader(src, "higashiyama", None)
    assert reader.payload["image_url"] == "/api/travel/places/pid_kiyomizu/photo"


async def test_compare_areas_preserves_refs_and_marks_best_index() -> None:
    src = Sources(user_id=USER_ID)
    built = await compare_areas(
        src,
        area_ids=[("#2", "okazaki"), ("#4", "nakagyo")],
        criteria=["transit", "crowds", "coffee"],
    )
    _assert_built_contract(built)

    assert built.template == "side_by_side_comparison"
    assert built.crumb == "Compare"
    cols = built.payload["columns"]
    assert [c["anchor_ref"] for c in cols] == ["#2", "#4"]
    assert [c["title"] for c in cols] == ["Okazaki", "Nakagyo"]
    assert [(a.ref, a.entity_id) for a in built.anchors] == [
        ("#2", "okazaki"),
        ("#4", "nakagyo"),
    ]

    metrics = {m["label"]: m for m in built.payload["metrics"]}
    assert metrics["Transit to Kyoto Station"]["values"] == ["~22 min", "~10 min"]
    assert metrics["Transit to Kyoto Station"]["best_index"] == 1
    assert metrics["Mornings before 9"]["best_index"] == 0  # Okazaki calmest
    assert metrics["Specialty coffee within 10 min walk"]["values"] == ["3 spots", "5 spots"]
    assert metrics["Specialty coffee within 10 min walk"]["best_index"] == 1
    assert metrics["Walkable before 8 am"]["best_index"] == 0  # Okazaki has 5 vs 4
    assert "Nanzen-ji grounds" in metrics["Walkable before 8 am"]["values"][0]


async def test_compare_areas_uses_live_routes_and_live_coffee_count() -> None:
    places = FakePlaces(
        {
            "specialty coffee okazaki": [
                Place(id="c1", name="Cafe 1", location=Point(35.0135, 135.7836)),
                Place(id="c2", name="Cafe 2", location=Point(35.0140, 135.7840)),
                Place(id="c3", name="Cafe 3", location=Point(35.0142, 135.7830)),
                Place(id="c4", name="Cafe 4", location=Point(35.0130, 135.7830)),
                Place(id="c5", name="Cafe 5", location=Point(35.0132, 135.7842)),
                # Far away (> 800m) should not be counted
                Place(id="far", name="Far Cafe", location=Point(35.0500, 135.7835)),
            ],
            "kiyomizu-dera, kyoto": [Place(id="pid_higa", name="Higashiyama")],
            "heian shrine, kyoto": [Place(id="pid_oka", name="Okazaki")],
            "kyoto station": [Place(id="pid_station", name="Kyoto Station")],
        }
    )
    routes = FakeRoutes(
        {
            "pid_higa": Leg(seconds=1500, metres=3500),  # 25 min
            "pid_oka": Leg(seconds=1080, metres=4200),  # 18 min
        }
    )
    built = await compare_areas(
        Sources(user_id=USER_ID, places=places, routes=routes),
        area_ids=[("#1", "higashiyama"), ("#2", "okazaki")],
        criteria=["transit", "coffee"],
    )
    _assert_built_contract(built)

    metrics = {m["label"]: m for m in built.payload["metrics"]}
    assert metrics["Transit to Kyoto Station"]["values"] == ["~25 min", "~18 min"]
    assert metrics["Transit to Kyoto Station"]["best_index"] == 1
    assert metrics["Specialty coffee within 10 min walk"]["values"] == ["4 spots", "5 spots"]
    assert metrics["Specialty coffee within 10 min walk"]["best_index"] == 1


async def test_area_reader_opens_morning_section_and_has_pin_label() -> None:
    src = Sources(user_id=USER_ID)
    built = await area_reader(src, "okazaki", question="What's walkable before 8 am?")
    _assert_built_contract(built)

    assert built.template == "deep_dive_reader"
    assert built.crumb == "Okazaki"
    assert built.payload["pin_label"] == "Pin Okazaki as basecamp"
    assert built.payload["pinned"] is False
    assert built.payload["source_label"] == SOURCE_LABEL

    sections = built.payload["sections"]
    assert [s["heading"] for s in sections] == [
        "Before 8 am",
        "Coffee",
        "Getting around",
        "Why stay here",
    ]
    assert [s["default_open"] for s in sections] == [True, False, False, False]
    assert [s["anchor_ref"] for s in sections] == ["#1", "#2", "#3", "#4"]
    assert len(built.anchors) == 4
    assert all(a.entity_type == "section" for a in built.anchors)
    assert "Nanzen-ji grounds" in sections[0]["body"]
    assert "Blue Bottle Coffee Kyoto Cafe" in sections[1]["body"]


async def test_area_reader_uses_live_ideas_when_available() -> None:
    ideas = FakeIdeas(
        [
            Idea(
                name="Lake Biwa Canal",
                area="Okazaki",
                kind="Nature",
                why="Quiet stone canal walk lined with cherry trees.",
                source=Source(
                    id=1,
                    title="Wikivoyage",
                    url="https://en.wikivoyage.org/wiki/Kyoto",
                    checked_on=date(2026, 3, 20),
                ),
            )
        ]
    )
    built = await area_reader(Sources(user_id=USER_ID, ideas=ideas), "okazaki", question=None)
    _assert_built_contract(built)
    sections = {s["heading"]: s for s in built.payload["sections"]}
    assert sections["Why stay here"]["default_open"] is True
    assert "Lake Biwa Canal" in sections["Why stay here"]["body"]


async def test_day_plan_day_1_from_okazaki_matches_storyboard() -> None:
    src = Sources(user_id=USER_ID)
    day = await day_plan(
        src, "okazaki", day_number=1, start_date=date(2026, 3, 25), rain_backup=True
    )

    assert day.key == "day_1"
    assert day.date == "2026-03-25"
    assert len(day.slots) == 6
    assert [s.anchor_ref for s in day.slots] == ["#1", "#2", "#3", "#4", "#5", "#6"]
    assert [s.start for s in day.slots] == ["07:30", "08:25", "09:00", "09:45", "12:00", "13:35"]
    assert [s.kind for s in day.slots] == ["sight", "walk", "cafe", "sight", "meal", "sight"]

    assert day.slots[0].title == "Nanzen-ji"
    assert day.slots[1].title == "Keage Incline"
    assert day.slots[3].title == "Heian Shrine"

    lunch = day.slots[4]
    assert "Lunch" in lunch.title
    assert lunch.start == "12:00"
    assert lunch.fixed_start is True
    assert lunch.rain_swap is None

    kiyomizu = day.slots[5]
    assert kiyomizu.title == "Kiyomizu-dera"
    assert kiyomizu.rain_swap == "Rain: Kyoto National Museum"

    # Transit is left for the feasibility module.
    assert all(s.transit_to_next_min is None and s.transit_mode is None for s in day.slots)
    assert all(s.lat is not None and s.lng is not None for s in day.slots)


async def test_day_plan_rain_backup_false_omits_rain_tags() -> None:
    day = await day_plan(Sources(user_id=USER_ID), "okazaki", 1, None, rain_backup=False)
    assert day.date is None
    assert all(s.rain_swap is None for s in day.slots)


async def test_trip_plan_validates_and_builds_n_days() -> None:
    src = Sources(user_id=USER_ID)
    built = await trip_plan(
        src,
        basecamp_id="okazaki",
        days=4,
        start_date=date(2026, 3, 25),
        rain_backup=True,
    )
    _assert_built_contract(built)

    assert built.template == "itinerary_timeline"
    assert built.title == "Kyoto · 4 days from Okazaki"
    assert built.crumb == "Day 1"
    assert built.payload["city"] == "Kyoto"
    assert built.payload["active_day"] == "day_1"
    assert built.payload["issues"] == []
    days = built.payload["days"]
    assert len(days) == 4
    assert [d["key"] for d in days] == ["day_1", "day_2", "day_3", "day_4"]
    assert [d["date"] for d in days] == ["2026-03-25", "2026-03-26", "2026-03-27", "2026-03-28"]
    assert len(built.anchors) == 6
    assert all(a.entity_type == "slot" for a in built.anchors)


async def test_live_failures_and_timeouts_fall_back_to_fixtures() -> None:
    raising_src = Sources(
        user_id=USER_ID,
        places=RaisingPlaces(),
        routes=RaisingRoutes(),
        timeout_s=0.1,
    )
    moodboard = await areas_moodboard(raising_src, "Kyoto", ["coffee"])
    _assert_built_contract(moodboard)
    assert all(item["image_url"] is None for item in moodboard.payload["items"])

    comparison = await compare_areas(raising_src, [("#1", "higashiyama"), ("#2", "okazaki")], [])
    _assert_built_contract(comparison)
    metrics = {m["label"]: m for m in comparison.payload["metrics"]}
    assert metrics["Transit to Kyoto Station"]["values"] == ["~18 min", "~22 min"]

    slow_src = Sources(
        user_id=USER_ID,
        places=SlowPlaces(delay_s=0.5),
        ideas=SlowIdeas(),
        timeout_s=0.05,
    )
    slow_moodboard = await areas_moodboard(slow_src, "Kyoto", [])
    _assert_built_contract(slow_moodboard)
    assert all(item["image_url"] is None for item in slow_moodboard.payload["items"])

    slow_reader = await area_reader(slow_src, "okazaki", "early morning")
    _assert_built_contract(slow_reader)
    assert slow_reader.payload["image_url"] is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("okazaki", "okazaki"),
        ("Okazaki", "okazaki"),
        ("Open Okazaki: what's walkable before 8?", "okazaki"),
        ("Okasaki", "okazaki"),
        ("Higashiyama", "higashiyama"),
        ("higashiyma", "higashiyama"),
        ("Higashi yama", "higashiyama"),
        ("Arashiyama", "arashiyama"),
        ("arashi yama", "arashiyama"),
        ("Arishiyama", "arashiyama"),
        ("Nakagyo", "nakagyo"),
        ("Nakagyō", "nakagyo"),
        ("nakagio", "nakagyo"),
        ("#2", None),
        ("Compare #1 and #2", None),
        ("Kyoto", None),
        ("", None),
    ],
)
def test_find_area(text: str, expected: str | None) -> None:
    assert find_area(text) == expected


async def test_compare_three_areas_and_other_basecamp_plans() -> None:
    src = Sources(user_id=USER_ID)
    built = await compare_areas(
        src,
        area_ids=[("#1", "higashiyama"), ("#2", "okazaki"), ("#4", "nakagyo")],
        criteria=["transit"],
    )
    _assert_built_contract(built)
    assert len(built.payload["columns"]) == 3
    assert [c["anchor_ref"] for c in built.payload["columns"]] == ["#1", "#2", "#4"]

    for area_id in ("higashiyama", "arashiyama", "nakagyo"):
        plan = await trip_plan(src, basecamp_id=area_id, days=2, start_date=None, rain_backup=True)
        _assert_built_contract(plan)
        assert len(plan.payload["days"]) == 2

    coffee_reader = await area_reader(src, "nakagyo", question="How is the coffee?")
    _assert_built_contract(coffee_reader)
    sections = {s["heading"]: s for s in coffee_reader.payload["sections"]}
    assert sections["Coffee"]["default_open"] is True
    assert sections["Before 8 am"]["default_open"] is False
