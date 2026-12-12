"""Curated Kyoto demo dataset for the unreleased Stage vertical slice.

Plain frozen dataclasses used both as deterministic test fixtures and as a fast fallback
whenever a live service (Google Places, Google Routes, IdeaFinder/Wikivoyage) is missing,
slow or errors. Coordinates are real WGS84 locations in Kyoto; uncertain opening times are
marked ``approx=True``.
"""

from dataclasses import dataclass

from nexus.unreleased.stage.schemas import SlotKind

SOURCE_LABEL = "Nexus Kyoto notes (demo data), Wikivoyage, Google Maps"

KYOTO_STATION_QUERY = "Kyoto Station, Kyoto"
KYOTO_STATION_LAT = 34.9858
KYOTO_STATION_LNG = 135.7588


@dataclass(frozen=True, slots=True)
class EarlyWalk:
    name: str
    opens: str  # "Always open (grounds)", "06:00", etc.


@dataclass(frozen=True, slots=True)
class CoffeeSpot:
    name: str
    lat: float
    lng: float
    opens: str  # "HH:MM" local usual opening time
    approx: bool = False


@dataclass(frozen=True, slots=True)
class AreaFixture:
    id: str
    name: str
    subtitle: str
    lat: float
    lng: float
    description: str
    morning_crowds: str
    midday_crowds: str
    morning_calm_rank: int  # 1 = calmest mornings before 9 am
    transit_to_station_min: int  # approximate public transport minutes to Kyoto Station
    getting_around: str
    walkable_before_8: tuple[EarlyWalk, ...]
    coffee_spots: tuple[CoffeeSpot, ...]


@dataclass(frozen=True, slots=True)
class PlaceFixture:
    id: str
    name: str
    area_id: str
    lat: float
    lng: float
    kind: SlotKind
    visit_min: int
    opening: str | None  # "HH:MM-HH:MM" local, or None if grounds are always open
    outdoor: bool = False
    rain_swap: str | None = None


AREAS: tuple[AreaFixture, ...] = (
    AreaFixture(
        id="higashiyama",
        name="Higashiyama",
        subtitle="Stone-paved temple lanes and wooden townhouses",
        lat=34.9985,
        lng=135.7785,
        description=(
            "Kyoto's historic eastern hillside runs from Yasaka Shrine south to Kiyomizu-dera "
            "along preserved machiya lanes. Before 8 am the alleys are quiet enough to hear "
            "footsteps, but tour buses fill the main slopes from mid-morning through afternoon."
        ),
        morning_crowds="Quiet before 8 am, busy by 9:30",
        midday_crowds="Very busy 10:00-16:00 (tour-bus rush)",
        morning_calm_rank=4,
        transit_to_station_min=18,
        getting_around=(
            "Direct city buses reach Kyoto Station from Kiyomizu-michi or Gion in about 18 min "
            "outside peak traffic; Keihan stations lie a 10-15 min walk west."
        ),
        walkable_before_8=(
            EarlyWalk("Kiyomizu-dera", "06:00"),
            EarlyWalk("Sannenzaka & Ninenzaka", "Always open"),
            EarlyWalk("Yasaka Shrine", "Always open (grounds)"),
            EarlyWalk("Gion Shirakawa", "Always open"),
        ),
        coffee_spots=(
            CoffeeSpot("% Arabica Kyoto Higashiyama", 34.9983, 135.7786, "09:00", approx=True),
            CoffeeSpot("here Kyoto Kiyomizu", 34.9955, 135.7775, "09:00", approx=True),
            CoffeeSpot("Loose Kyoto", 34.9963, 135.7805, "09:00", approx=True),
            CoffeeSpot("Dongree Coffee Stand", 34.9994, 135.7745, "10:00", approx=True),
        ),
    ),
    AreaFixture(
        id="okazaki",
        name="Okazaki",
        subtitle="Canal walks, museum parklands and Nanzen-ji",
        lat=35.0135,
        lng=135.7835,
        description=(
            "A leafy cultural pocket north of Higashiyama anchored by Heian Shrine, museums, "
            "and the Lake Biwa Canal leading straight to Nanzen-ji and the Philosopher's Path. "
            "Mornings stay calm well past 8 am, with far less tour-bus congestion than southern "
            "Higashiyama."
        ),
        morning_crowds="Very quiet before 9 am, minimal bus rush",
        midday_crowds="Moderate around Heian Shrine, calm along canals",
        morning_calm_rank=1,
        transit_to_station_min=22,
        getting_around=(
            "Higashiyama and Keage stations on the Tozai subway line connect to Kyoto Station "
            "via Karasuma Oike in roughly 22 min; city buses also run along Jingu-michi."
        ),
        walkable_before_8=(
            EarlyWalk("Nanzen-ji grounds", "Always open (outer grounds)"),
            EarlyWalk("Keage Incline", "Always open"),
            EarlyWalk("Philosopher's Path", "Always open"),
            EarlyWalk("Heian Shrine grounds", "06:00"),
            EarlyWalk("Okazaki Canal", "Always open"),
        ),
        coffee_spots=(
            CoffeeSpot("Blue Bottle Coffee Kyoto Cafe", 35.0112, 135.7897, "09:00", approx=True),
            CoffeeSpot("ENFUSE (KYOCERA Museum)", 35.0126, 135.7837, "09:00", approx=True),
            CoffeeSpot("STYLE COFFEE", 35.0175, 135.7779, "09:00", approx=True),
        ),
    ),
    AreaFixture(
        id="arashiyama",
        name="Arashiyama",
        subtitle="Riverside hills, bamboo grove and Zen gardens",
        lat=35.0145,
        lng=135.6765,
        description=(
            "Set against wooded hills on Kyoto's western edge along the Katsura River, "
            "Arashiyama pairs dramatic early walks with a slower evening pace once day-trippers "
            "leave. Expect heavy midday crowds around the bamboo grove and longer cross-city rides "
            "to eastern temples."
        ),
        morning_crowds="Peaceful before 8 am, builds quickly after 9",
        midday_crowds="Very busy 10:00-16:00 near Bamboo Grove",
        morning_calm_rank=3,
        transit_to_station_min=25,
        getting_around=(
            "JR Sagano Line trains reach Kyoto Station from Saga-Arashiyama in about 17 min plus "
            "an 8 min walk to the riverfront; Randen trams head east toward central Kyoto."
        ),
        walkable_before_8=(
            EarlyWalk("Arashiyama Bamboo Grove", "Always open"),
            EarlyWalk("Togetsukyo Bridge & Katsura River", "Always open"),
            EarlyWalk("Kameyama Park", "Always open"),
            EarlyWalk("Saga Toriimoto Preserved Street", "Always open"),
        ),
        coffee_spots=(
            CoffeeSpot("% Arabica Kyoto Arashiyama", 35.0138, 135.6750, "09:00", approx=True),
            CoffeeSpot(
                "Bread, Espresso & Arashiyama Garden", 35.0163, 135.6767, "08:00", approx=True
            ),
            CoffeeSpot("Coffee Shop Yamamoto", 35.0177, 135.6798, "07:00", approx=True),
        ),
    ),
    AreaFixture(
        id="nakagyo",
        name="Nakagyo",
        subtitle="Central grid, early coffee roasters and Nishiki",
        lat=35.0085,
        lng=135.7625,
        description=(
            "Kyoto's flat central ward puts subway lines, Nishiki Market, and the city's densest "
            "cluster of specialty coffee roasters within a short walk. Side streets are calm in "
            "the early morning, though it feels more urban than temple-lined Higashiyama or "
            "Okazaki."
        ),
        morning_crowds="Quiet side streets before 9 am, urban feel",
        midday_crowds="Busy 11:00-16:00 around Nishiki and arcades",
        morning_calm_rank=2,
        transit_to_station_min=10,
        getting_around=(
            "Karasuma Oike sits on both subway lines, reaching Kyoto Station directly in about "
            "10 min door-to-door and connecting easily to eastern and western sights."
        ),
        walkable_before_8=(
            EarlyWalk("Kamo River paths", "Always open"),
            EarlyWalk("Takase River canal walk", "Always open"),
            EarlyWalk("Kyoto Gyoen National Garden", "Always open"),
            EarlyWalk("Rokkakudo Temple", "06:00"),
        ),
        coffee_spots=(
            CoffeeSpot("Weekenders Coffee Tominokoji", 35.0063, 135.7646, "07:30", approx=True),
            CoffeeSpot(
                "Ogawa Coffee Laboratory Sakaimachi", 35.0056, 135.7621, "07:00", approx=True
            ),
            CoffeeSpot("Sentido", 35.0110, 135.7615, "07:30", approx=True),
            CoffeeSpot("here Kyoto", 35.0102, 135.7582, "08:00", approx=True),
            CoffeeSpot("Smart Coffee", 35.0091, 135.7675, "08:00", approx=True),
        ),
    ),
)

# The landmark whose Places photo stands for each area (a bare area name often has no photo).
AREA_LANDMARKS: dict[str, str] = {
    "higashiyama": "Kiyomizu-dera",
    "okazaki": "Heian Shrine",
    "arashiyama": "Arashiyama Bamboo Grove",
    "nakagyo": "Nishiki Market",
}

AREAS_BY_ID: dict[str, AreaFixture] = {area.id: area for area in AREAS}


PLACES: tuple[PlaceFixture, ...] = (
    PlaceFixture(
        id="nanzenji",
        name="Nanzen-ji",
        area_id="okazaki",
        lat=35.0112,
        lng=135.7936,
        kind="sight",
        visit_min=60,
        opening=None,
        outdoor=True,
        rain_swap="Rain: Kyoto Municipal Museum of Art",
    ),
    PlaceFixture(
        id="keage_incline",
        name="Keage Incline",
        area_id="okazaki",
        lat=35.0094,
        lng=135.7897,
        kind="walk",
        visit_min=35,
        opening=None,
        outdoor=True,
        rain_swap="Rain: Kyoto Municipal Museum of Art",
    ),
    PlaceFixture(
        id="philosophers_path",
        name="Philosopher's Path",
        area_id="okazaki",
        lat=35.0218,
        lng=135.7955,
        kind="walk",
        visit_min=60,
        opening=None,
        outdoor=True,
        rain_swap="Rain: Kyoto Municipal Museum of Art",
    ),
    PlaceFixture(
        id="heian_shrine",
        name="Heian Shrine",
        area_id="okazaki",
        lat=35.0160,
        lng=135.7824,
        kind="sight",
        visit_min=55,
        opening="06:00-17:30",
        outdoor=True,
        rain_swap="Rain: Kyoto Municipal Museum of Art",
    ),
    PlaceFixture(
        id="kyoto_national_museum",
        name="Kyoto National Museum",
        area_id="higashiyama",
        lat=34.9899,
        lng=135.7731,
        kind="sight",
        visit_min=90,
        opening="09:30-17:00",
        outdoor=False,
    ),
    PlaceFixture(
        id="kiyomizu_dera",
        name="Kiyomizu-dera",
        area_id="higashiyama",
        lat=34.9949,
        lng=135.7850,
        kind="sight",
        visit_min=90,
        opening="06:00-18:00",
        outdoor=True,
        rain_swap="Rain: Kyoto National Museum",
    ),
    PlaceFixture(
        id="sannenzaka_ninenzaka",
        name="Sannenzaka & Ninenzaka",
        area_id="higashiyama",
        lat=34.9977,
        lng=135.7808,
        kind="walk",
        visit_min=45,
        opening=None,
        outdoor=True,
        rain_swap="Rain: Kyoto National Museum",
    ),
    PlaceFixture(
        id="yasaka_shrine",
        name="Yasaka Shrine",
        area_id="higashiyama",
        lat=35.0037,
        lng=135.7786,
        kind="sight",
        visit_min=40,
        opening=None,
        outdoor=True,
        rain_swap="Rain: Kyoto National Museum",
    ),
    PlaceFixture(
        id="gion_shirakawa",
        name="Gion Shirakawa",
        area_id="higashiyama",
        lat=35.0063,
        lng=135.7734,
        kind="walk",
        visit_min=40,
        opening=None,
        outdoor=True,
        rain_swap="Rain: Kyoto National Museum",
    ),
    PlaceFixture(
        id="nishiki_market",
        name="Nishiki Market",
        area_id="nakagyo",
        lat=35.0050,
        lng=135.7649,
        kind="shopping",
        visit_min=60,
        opening="09:30-17:30",
        outdoor=False,
    ),
    PlaceFixture(
        id="kyoto_municipal_museum",
        name="Kyoto Municipal Museum of Art",
        area_id="okazaki",
        lat=35.0128,
        lng=135.7836,
        kind="sight",
        visit_min=75,
        opening="10:00-18:00",
        outdoor=False,
    ),
    PlaceFixture(
        id="okazaki_lunch",
        name="Lunch near Okazaki",
        area_id="okazaki",
        lat=35.0148,
        lng=135.7866,
        kind="meal",
        visit_min=75,
        opening="11:00-15:00",
        outdoor=False,
    ),
    PlaceFixture(
        id="gion_lunch",
        name="Lunch in Higashiyama",
        area_id="higashiyama",
        lat=35.0025,
        lng=135.7755,
        kind="meal",
        visit_min=60,
        opening="11:30-15:00",
        outdoor=False,
    ),
    PlaceFixture(
        id="nishiki_lunch",
        name="Lunch near Nishiki",
        area_id="nakagyo",
        lat=35.0056,
        lng=135.7662,
        kind="meal",
        visit_min=60,
        opening="11:30-15:00",
        outdoor=False,
    ),
    PlaceFixture(
        id="arashiyama_lunch",
        name="Lunch near Togetsukyo",
        area_id="arashiyama",
        lat=35.0137,
        lng=135.6774,
        kind="meal",
        visit_min=60,
        opening="11:30-15:00",
        outdoor=False,
    ),
    PlaceFixture(
        id="blue_bottle_nanzenji",
        name="Blue Bottle Coffee Kyoto (Nanzen-ji)",
        area_id="okazaki",
        lat=35.0112,
        lng=135.7897,
        kind="cafe",
        visit_min=30,
        opening="09:00-18:00",
        outdoor=False,
    ),
    PlaceFixture(
        id="arabica_higashiyama",
        name="% Arabica Kyoto Higashiyama",
        area_id="higashiyama",
        lat=34.9983,
        lng=135.7786,
        kind="cafe",
        visit_min=30,
        opening="09:00-18:00",
        outdoor=False,
    ),
    PlaceFixture(
        id="weekenders_coffee",
        name="Weekenders Coffee Tominokoji",
        area_id="nakagyo",
        lat=35.0063,
        lng=135.7646,
        kind="cafe",
        visit_min=30,
        opening="07:30-18:00",
        outdoor=False,
    ),
    PlaceFixture(
        id="arabica_arashiyama",
        name="% Arabica Kyoto Arashiyama",
        area_id="arashiyama",
        lat=35.0138,
        lng=135.6750,
        kind="cafe",
        visit_min=30,
        opening="09:00-18:00",
        outdoor=False,
    ),
    PlaceFixture(
        id="arashiyama_bamboo",
        name="Arashiyama Bamboo Grove",
        area_id="arashiyama",
        lat=35.0170,
        lng=135.6713,
        kind="walk",
        visit_min=45,
        opening=None,
        outdoor=True,
        rain_swap="Rain: Kyoto National Museum",
    ),
    PlaceFixture(
        id="tenryuji",
        name="Tenryu-ji",
        area_id="arashiyama",
        lat=35.0157,
        lng=135.6738,
        kind="sight",
        visit_min=60,
        opening="08:30-17:00",
        outdoor=True,
        rain_swap="Rain: Kyoto Municipal Museum of Art",
    ),
)

PLACES_BY_ID: dict[str, PlaceFixture] = {place.id: place for place in PLACES}
