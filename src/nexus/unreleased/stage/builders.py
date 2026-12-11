"""Template payload builders for the unreleased Stage demo.

Pure-ish async builders that query live travel services first (with a per-call timeout and
broad fallback) and fall back cleanly to the curated Kyoto fixtures whenever a service is
unconfigured, slow, or fails. Every returned ``Built.payload`` is validated with
``schemas.validate_payload`` before returning.
"""

import asyncio
import difflib
import logging
import re
import unicodedata
from collections.abc import Awaitable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Protocol

from nexus.application.ideas import Ideas
from nexus.application.routes import Leg
from nexus.domain.ledger import UserId
from nexus.domain.places import Place, Point, metres_between
from nexus.domain.routes import Mode
from nexus.unreleased.stage.fixtures import (
    AREAS,
    AREAS_BY_ID,
    KYOTO_STATION_LAT,
    KYOTO_STATION_LNG,
    KYOTO_STATION_QUERY,
    PLACES_BY_ID,
    SOURCE_LABEL,
    AreaFixture,
)
from nexus.unreleased.stage.schemas import (
    ComparisonColumn,
    ComparisonMetric,
    DeepDiveReaderPayload,
    ItineraryDay,
    ItinerarySlot,
    ItineraryTimelinePayload,
    MoodboardItem,
    ReaderSection,
    SideBySideComparisonPayload,
    TemplateId,
    VisualMoodboardPayload,
    VoiceAnchor,
    validate_payload,
)

log = logging.getLogger(__name__)

COFFEE_RADIUS_M = 800.0
MAX_CHIP_LEN = 48


class PlacesLike(Protocol):
    async def search(self, user_id: UserId, query: str) -> list[Place]: ...


class RoutesLike(Protocol):
    async def leg(
        self, user_id: UserId, origin: str, destination: str, mode: Mode
    ) -> Leg | None: ...


class IdeasLike(Protocol):
    async def find(self, user_id: UserId, destination: str, what: str) -> Ideas: ...


@dataclass(frozen=True)
class Sources:
    user_id: UserId
    places: PlacesLike | None = None
    routes: RoutesLike | None = None
    ideas: IdeasLike | None = None
    timeout_s: float = 2.5


@dataclass(frozen=True)
class Built:
    template: TemplateId
    title: str
    glasses_chip: str
    crumb: str
    anchors: list[VoiceAnchor]
    payload: dict[str, Any]
    spoken: str


type AreaRef = tuple[str, str] | str


async def _live[T](coro: Awaitable[T], timeout_s: float, label: str) -> T | None:
    """Run one live service call under a timeout, returning None on any failure."""
    try:
        return await asyncio.wait_for(coro, timeout=timeout_s)
    except Exception:
        log.info("stage live call %s failed; using fixtures", label, exc_info=True)
        return None


def _chip(text: str) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= MAX_CHIP_LEN:
        return cleaned
    return cleaned[: MAX_CHIP_LEN - 1].rstrip() + "…"


def _photo_url(place_id: str | None) -> str | None:
    return f"/api/travel/places/{place_id}/photo" if place_id else None


def _fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_ish = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return ascii_ish.casefold()


_AREA_ALIASES: dict[str, tuple[str, ...]] = {
    "higashiyama": (
        "higashiyama",
        "higashi yama",
        "higashiyma",
        "higasiyama",
        "higashyama",
        "higashiyamma",
        "higashiyam",
        "higashijima",
    ),
    "okazaki": (
        "okazaki",
        "okasaki",
        "okasagi",
        "okazaky",
        "okazki",
        "okazak",
        "okazake",
        "okozaki",
    ),
    "arashiyama": (
        "arashiyama",
        "arashi yama",
        "arashiyma",
        "arasiyama",
        "arashyama",
        "arashiyamma",
        "arashiyam",
        "arishiyama",
        "arashijima",
    ),
    "nakagyo": (
        "nakagyo",
        "nakagyo-ku",
        "nakagyo ku",
        "nakagio",
        "nakagyou",
        "nakagiyo",
        "nakayo",
        "nakago",
        "nakajo",
    ),
}

_CANONICAL_NAMES: tuple[str, ...] = tuple(AREAS_BY_ID.keys())


def find_area(text: str) -> str | None:
    """Resolve a Kyoto area slug from free text (without anchor refs like ``#2``),
    tolerating case, macrons, spacing and common speech/spelling slips."""
    folded = _fold(text)
    if not folded.strip():
        return None

    # 1. Exact alias substring match on word boundaries; earliest occurrence wins.
    best_pos: int | None = None
    best_area: str | None = None
    for area_id, aliases in _AREA_ALIASES.items():
        for alias in aliases:
            match = re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", folded)
            if match is not None and (best_pos is None or match.start() < best_pos):
                best_pos = match.start()
                best_area = area_id
    if best_area is not None:
        return best_area

    # 2. Conservative fuzzy match over alpha tokens and joined adjacent pairs.
    tokens = re.findall(r"[a-z]+", folded)
    candidates: list[str] = [t for t in tokens if len(t) >= 5]
    candidates.extend(
        f"{tokens[i]}{tokens[i + 1]}"
        for i in range(len(tokens) - 1)
        if len(tokens[i]) + len(tokens[i + 1]) >= 6
    )
    for token in candidates:
        close = difflib.get_close_matches(token, _CANONICAL_NAMES, n=1, cutoff=0.78)
        if close:
            return close[0]
    return None


def _require_area(area_id: str) -> AreaFixture:
    found = AREAS_BY_ID.get(area_id)
    if found is not None:
        return found
    resolved = find_area(area_id)
    if resolved is not None:
        return AREAS_BY_ID[resolved]
    raise ValueError(f"Unknown Kyoto area: {area_id!r}")


async def _search_area_place(src: Sources, area: AreaFixture, city: str) -> Place | None:
    if src.places is None:
        return None
    found = await _live(
        src.places.search(src.user_id, f"{area.name}, {city}"),
        src.timeout_s,
        f"places.search:{area.id}",
    )
    return found[0] if found else None


async def _search_station_place_id(src: Sources) -> str | None:
    if src.places is None:
        return None
    found = await _live(
        src.places.search(src.user_id, KYOTO_STATION_QUERY),
        src.timeout_s,
        "places.search:kyoto_station",
    )
    return found[0].id if found and found[0].id else None


async def _transit_minutes(
    src: Sources,
    area: AreaFixture,
    area_place_id: str | None,
    station_place_id: str | None,
) -> int:
    if src.routes is None:
        return area.transit_to_station_min
    if src.places is not None:
        if not area_place_id or not station_place_id:
            return area.transit_to_station_min
        origin, destination = area_place_id, station_place_id
    else:
        origin = f"{area.lat},{area.lng}"
        destination = f"{KYOTO_STATION_LAT},{KYOTO_STATION_LNG}"
    leg = await _live(
        src.routes.leg(src.user_id, origin, destination, Mode.TRANSIT),
        src.timeout_s,
        f"routes.leg:{area.id}",
    )
    if leg is None or leg.seconds <= 0:
        return area.transit_to_station_min
    return max(1, round(leg.seconds / 60))


async def _coffee_count_within_800m(src: Sources, area: AreaFixture) -> int:
    centre = Point(area.lat, area.lng)
    fixture_count = sum(
        1
        for spot in area.coffee_spots
        if metres_between(centre, Point(spot.lat, spot.lng)) <= COFFEE_RADIUS_M
    )
    if src.places is None:
        return fixture_count
    found = await _live(
        src.places.search(src.user_id, f"specialty coffee {area.name} Kyoto"),
        src.timeout_s,
        f"places.coffee:{area.id}",
    )
    if not found:
        return fixture_count
    live_ids = {
        p.id or p.name
        for p in found
        if p.location is not None and metres_between(centre, p.location) <= COFFEE_RADIUS_M
    }
    return len(live_ids) if live_ids else fixture_count


def _tailored_subtitle(area: AreaFixture, wants: Sequence[str]) -> str:
    joined = " ".join(wants).casefold()
    extras: list[str] = []
    if any(w in joined for w in ("quiet", "morning", "early", "calm", "rush", "crowd")):
        extras.append(area.morning_crowds)
    if any(w in joined for w in ("coffee", "cafe", "café", "espresso")):
        earliest = min(spot.opens for spot in area.coffee_spots)
        extras.append(f"{len(area.coffee_spots)} coffee spots (from {earliest})")
    if any(w in joined for w in ("transit", "train", "station", "bus")):
        extras.append(f"~{area.transit_to_station_min} min to Kyoto Station")
    if not extras:
        return area.subtitle
    return " · ".join(extras[:2])


async def areas_moodboard(src: Sources, city: str, wants: Sequence[str]) -> Built:
    """Build the 2x2 Kyoto areas moodboard (#1 Higashiyama .. #4 Nakagyo)."""
    city_label = " ".join(city.split()) or "Kyoto"
    live_places = await asyncio.gather(
        *(_search_area_place(src, area, city_label) for area in AREAS)
    )

    items: list[MoodboardItem] = []
    anchors: list[VoiceAnchor] = []
    for idx, (area, live_place) in enumerate(zip(AREAS, live_places, strict=True), start=1):
        ref = f"#{idx}"
        pid = live_place.id if live_place and live_place.id else None
        attribution = ""
        if live_place is not None:
            attribution = (
                live_place.photo.author
                if live_place.photo and live_place.photo.author
                else "Google Maps"
            )
        lat = live_place.location.lat if live_place and live_place.location else area.lat
        lng = live_place.location.lng if live_place and live_place.location else area.lng
        items.append(
            MoodboardItem(
                anchor_ref=ref,
                title=area.name,
                subtitle=_tailored_subtitle(area, wants),
                image_url=_photo_url(pid),
                attribution=attribution,
                place_id=pid,
                lat=lat,
                lng=lng,
            )
        )
        anchors.append(VoiceAnchor(ref=ref, entity_type="area", entity_id=area.id, label=area.name))

    payload = validate_payload(
        "visual_moodboard",
        VisualMoodboardPayload(layout="2x2", items=items).model_dump(mode="json"),
    )
    names = ", ".join(a.name for a in AREAS[:-1]) + f", and {AREAS[-1].name}"
    spoken = f"Here are four {city_label} areas: {names}. Which two fit best for a basecamp?"
    return Built(
        template="visual_moodboard",
        title=f"{city_label} neighbourhoods",
        glasses_chip=_chip(f"{city_label} · {len(AREAS)} areas"),
        crumb="Moodboard",
        anchors=anchors,
        payload=payload,
        spoken=spoken,
    )


def _best_min(values: Sequence[int]) -> int | None:
    if not values:
        return None
    low = min(values)
    winners = [i for i, v in enumerate(values) if v == low]
    return winners[0] if len(winners) == 1 else None


def _best_max(values: Sequence[int]) -> int | None:
    if not values:
        return None
    high = max(values)
    winners = [i for i, v in enumerate(values) if v == high]
    return winners[0] if len(winners) == 1 else None


def _normalise_area_refs(area_ids: Sequence[AreaRef]) -> list[tuple[str, AreaFixture]]:
    resolved: list[tuple[str, AreaFixture]] = []
    seen: set[str] = set()
    for idx, entry in enumerate(area_ids, start=1):
        if isinstance(entry, tuple):
            ref, raw_id = entry
        else:
            ref, raw_id = f"#{idx}", entry
        slug = raw_id if raw_id in AREAS_BY_ID else find_area(raw_id)
        if slug is None or slug in seen:
            continue
        seen.add(slug)
        clean_ref = ref if ref.startswith("#") else f"#{ref}"
        resolved.append((clean_ref, AREAS_BY_ID[slug]))
        if len(resolved) == 3:
            break
    if len(resolved) < 2:
        for idx, area in enumerate(AREAS, start=1):
            if area.id not in seen:
                resolved.append((f"#{idx}", area))
                seen.add(area.id)
            if len(resolved) == 2:
                break
    return resolved


async def compare_areas(
    src: Sources,
    area_ids: Sequence[AreaRef],
    criteria: Sequence[str] = (),
) -> Built:
    """Compare 2-3 Kyoto areas side by side, preserving moodboard anchor refs."""
    _ = criteria  # All four core basecamp metrics are always computed deterministically.
    pairs = _normalise_area_refs(area_ids)
    areas = [area for _, area in pairs]

    area_places_task = asyncio.gather(*(_search_area_place(src, a, "Kyoto") for a in areas))
    coffee_counts_task = asyncio.gather(*(_coffee_count_within_800m(src, a) for a in areas))
    station_task = _search_station_place_id(src)
    area_places, coffee_counts, station_place_id = await asyncio.gather(
        area_places_task, coffee_counts_task, station_task
    )

    transit_mins = list(
        await asyncio.gather(
            *(
                _transit_minutes(
                    src,
                    area,
                    live.id if live and live.id else None,
                    station_place_id,
                )
                for area, live in zip(areas, area_places, strict=True)
            )
        )
    )

    best_transit = _best_min(transit_mins)
    best_morning = _best_min([a.morning_calm_rank for a in areas])
    best_coffee = _best_max(coffee_counts)
    walk_counts = [len(a.walkable_before_8) for a in areas]
    best_walks = _best_max(walk_counts)

    columns: list[ComparisonColumn] = []
    anchors: list[VoiceAnchor] = []
    for idx, ((ref, area), live_place) in enumerate(zip(pairs, area_places, strict=True)):
        pid = live_place.id if live_place and live_place.id else None
        badge = "Calmest mornings" if idx == best_morning else None
        columns.append(
            ComparisonColumn(
                anchor_ref=ref,
                title=area.name,
                subtitle=area.subtitle,
                image_url=_photo_url(pid),
                badge=badge,
            )
        )
        anchors.append(VoiceAnchor(ref=ref, entity_type="area", entity_id=area.id, label=area.name))

    metrics = [
        ComparisonMetric(
            label="Transit to Kyoto Station",
            values=[f"~{mins} min" for mins in transit_mins],
            best_index=best_transit,
        ),
        ComparisonMetric(
            label="Mornings before 9",
            values=[area.morning_crowds for area in areas],
            best_index=best_morning,
        ),
        ComparisonMetric(
            label="Specialty coffee within 10 min walk",
            values=[f"{count} {'spot' if count == 1 else 'spots'}" for count in coffee_counts],
            best_index=best_coffee,
        ),
        ComparisonMetric(
            label="Walkable before 8 am",
            values=[
                f"{len(area.walkable_before_8)} "
                f"({area.walkable_before_8[0].name}, {area.walkable_before_8[1].name})"
                for area in areas
            ],
            best_index=best_walks,
        ),
    ]

    payload = validate_payload(
        "side_by_side_comparison",
        SideBySideComparisonPayload(columns=columns, metrics=metrics).model_dump(mode="json"),
    )
    title = " vs ".join(area.name for area in areas)
    summary_parts = [
        f"{area.name} ~{mins} min ({count} coffee)"
        for area, mins, count in zip(areas, transit_mins, coffee_counts, strict=True)
    ]
    if len(summary_parts) == 2:
        lead = f"To Kyoto Station: {summary_parts[0]} and {summary_parts[1]}."
    else:
        lead = f"To Kyoto Station: {', '.join(summary_parts[:-1])}, and {summary_parts[-1]}."
    if best_morning is not None:
        tail = f" {areas[best_morning].name} has the calmest mornings; which one should we open?"
    else:
        tail = " Which one should we open?"

    return Built(
        template="side_by_side_comparison",
        title=title,
        glasses_chip=_chip(f"Compare · {title}"),
        crumb="Compare",
        anchors=anchors,
        payload=payload,
        spoken=lead + tail,
    )


def _open_section_key(question: str | None) -> str:
    q = (question or "").casefold()
    if any(
        kw in q for kw in ("early", "morning", "before 8", "8 am", "8am", "dawn", "walkable")
    ) or bool(re.search(r"\b8\b", q)):
        return "before_8"
    if any(kw in q for kw in ("coffee", "cafe", "café", "espresso", "roast")):
        return "coffee"
    if any(kw in q for kw in ("transit", "train", "bus", "station", "subway", "around")):
        return "getting_around"
    return "why_stay"


async def _why_stay_body(src: Sources, area: AreaFixture) -> str:
    if src.ideas is None:
        return area.description
    found: Ideas | None = await _live(
        src.ideas.find(src.user_id, f"{area.name}, Kyoto", "staying here and neighbourhood notes"),
        src.timeout_s,
        f"ideas.find:{area.id}",
    )
    if found is None or not found.ideas:
        return area.description
    highlights = "\n".join(f"- {idea.name}: {idea.why}" for idea in found.ideas[:3])
    return f"{area.description}\n\nHighlights:\n{highlights}"


async def area_reader(src: Sources, area_id: str, question: str | None) -> Built:
    """Build the deep_dive_reader payload for a single Kyoto area."""
    area = _require_area(area_id)
    live_place, station_pid, why_body = await asyncio.gather(
        _search_area_place(src, area, "Kyoto"),
        _search_station_place_id(src),
        _why_stay_body(src, area),
    )
    pid = live_place.id if live_place and live_place.id else None
    transit_min = await _transit_minutes(src, area, pid, station_pid)
    open_key = _open_section_key(question)

    before_8_body = "\n".join(f"- {walk.name} ({walk.opens})" for walk in area.walkable_before_8)
    coffee_body = "\n".join(
        f"- {spot.name} — opens ~{spot.opens} (approx.)"
        if spot.approx
        else f"- {spot.name} — opens {spot.opens}"
        for spot in area.coffee_spots
    )
    getting_around_body = f"About {transit_min} min to Kyoto Station. {area.getting_around}"

    section_specs: tuple[tuple[str, str, str, str], ...] = (
        (
            "before_8",
            "Before 8 am",
            f"{len(area.walkable_before_8)} early spots · {area.morning_crowds}",
            before_8_body,
        ),
        (
            "coffee",
            "Coffee",
            f"{len(area.coffee_spots)} specialty spots within 10 min walk",
            coffee_body,
        ),
        (
            "getting_around",
            "Getting around",
            f"~{transit_min} min to Kyoto Station by public transport",
            getting_around_body,
        ),
        (
            "why_stay",
            "Why stay here",
            area.subtitle,
            why_body,
        ),
    )

    sections: list[ReaderSection] = []
    anchors: list[VoiceAnchor] = []
    for idx, (slug, heading, summary, body) in enumerate(section_specs, start=1):
        ref = f"#{idx}"
        sections.append(
            ReaderSection(
                anchor_ref=ref,
                heading=heading,
                summary=summary,
                body=body,
                default_open=(slug == open_key),
            )
        )
        anchors.append(
            VoiceAnchor(
                ref=ref,
                entity_type="section",
                entity_id=f"{area.id}:{slug}",
                label=heading,
            )
        )

    payload = validate_payload(
        "deep_dive_reader",
        DeepDiveReaderPayload(
            subtitle=area.subtitle,
            image_url=_photo_url(pid),
            source_label=SOURCE_LABEL,
            sections=sections,
            pin_label=f"Pin {area.name} as basecamp",
            pinned=False,
        ).model_dump(mode="json"),
    )

    if open_key == "before_8":
        w0, w1 = area.walkable_before_8[0].name, area.walkable_before_8[1].name
        spoken = (
            f"Before 8 am in {area.name}, {len(area.walkable_before_8)} spots are walkable "
            f"including {w0} and {w1}. Want to pin {area.name} as basecamp?"
        )
    else:
        spoken = (
            f"{area.name} is ~{transit_min} min to Kyoto Station with "
            f"{len(area.coffee_spots)} nearby coffee spots and "
            f"{len(area.walkable_before_8)} early walks. Want to pin {area.name} as basecamp?"
        )

    return Built(
        template="deep_dive_reader",
        title=area.name,
        glasses_chip=_chip(f"{area.name} · basecamp notes"),
        crumb=area.name,
        anchors=anchors,
        payload=payload,
        spoken=spoken,
    )


@dataclass(frozen=True, slots=True)
class _SlotSpec:
    place_id: str
    start: str
    fixed_start: bool = False
    duration_override: int | None = None


@dataclass(frozen=True, slots=True)
class _DayTemplate:
    theme: str
    stops: tuple[_SlotSpec, ...]


# Day 1 from Okazaki: the exact 6-stop storyboard day.
_DAY_OKAZAKI_STORYBOARD = _DayTemplate(
    theme="Okazaki & Higashiyama",
    stops=(
        # Timed for the demo's co-edit beat: moving Kiyomizu-dera above the 12:00 lunch makes
        # it run late, and the feasibility check offers the one-tap shift to 12:45.
        _SlotSpec("nanzenji", "07:30", duration_override=45),
        _SlotSpec("keage_incline", "08:25", duration_override=30),
        _SlotSpec("blue_bottle_nanzenji", "09:00"),
        _SlotSpec("heian_shrine", "09:45", duration_override=45),
        _SlotSpec("okazaki_lunch", "12:00", fixed_start=True),
        _SlotSpec("kiyomizu_dera", "13:35", duration_override=75),
    ),
)

_DAY_PHILOSOPHER_GION = _DayTemplate(
    theme="Philosopher's Path & Gion",
    stops=(
        _SlotSpec("philosophers_path", "08:00"),
        _SlotSpec("kyoto_municipal_museum", "10:00"),
        _SlotSpec("gion_lunch", "12:00", fixed_start=True),
        _SlotSpec("sannenzaka_ninenzaka", "13:45"),
        _SlotSpec("yasaka_shrine", "14:45"),
        _SlotSpec("gion_shirakawa", "15:45"),
    ),
)

_DAY_HIGASHIYAMA = _DayTemplate(
    theme="Higashiyama & Gion",
    stops=(
        _SlotSpec("kiyomizu_dera", "07:30"),
        _SlotSpec("sannenzaka_ninenzaka", "09:15"),
        _SlotSpec("arabica_higashiyama", "10:15"),
        _SlotSpec("yasaka_shrine", "11:00"),
        _SlotSpec("gion_lunch", "12:00", fixed_start=True),
        _SlotSpec("gion_shirakawa", "14:00"),
    ),
)

_DAY_ARASHIYAMA = _DayTemplate(
    theme="Arashiyama",
    stops=(
        _SlotSpec("arashiyama_bamboo", "07:30"),
        _SlotSpec("tenryuji", "08:30"),
        _SlotSpec("arabica_arashiyama", "09:45"),
        _SlotSpec("arashiyama_lunch", "12:00", fixed_start=True),
        _SlotSpec("kyoto_national_museum", "14:30"),
    ),
)

_DAY_NAKAGYO = _DayTemplate(
    theme="Nakagyo & Nishiki",
    stops=(
        _SlotSpec("weekenders_coffee", "08:00"),
        _SlotSpec("nishiki_market", "09:30"),
        _SlotSpec("nishiki_lunch", "12:00", fixed_start=True),
        _SlotSpec("kyoto_national_museum", "14:00"),
    ),
)

_BASECAMP_DAYS: dict[str, tuple[_DayTemplate, ...]] = {
    "okazaki": (
        _DAY_OKAZAKI_STORYBOARD,
        _DAY_PHILOSOPHER_GION,
        _DAY_ARASHIYAMA,
        _DAY_NAKAGYO,
    ),
    "higashiyama": (
        _DAY_HIGASHIYAMA,
        _DAY_OKAZAKI_STORYBOARD,
        _DAY_ARASHIYAMA,
        _DAY_NAKAGYO,
    ),
    "arashiyama": (
        _DAY_ARASHIYAMA,
        _DAY_OKAZAKI_STORYBOARD,
        _DAY_HIGASHIYAMA,
        _DAY_NAKAGYO,
    ),
    "nakagyo": (
        _DAY_NAKAGYO,
        _DAY_OKAZAKI_STORYBOARD,
        _DAY_HIGASHIYAMA,
        _DAY_ARASHIYAMA,
    ),
}


async def day_plan(
    src: Sources,
    basecamp_id: str,
    day_number: int,
    start_date: date | None,
    rain_backup: bool,
) -> ItineraryDay:
    """Build one Kyoto itinerary day from fixtures (without computing transit)."""
    _ = src  # Transit times are computed later by the deterministic feasibility module.
    if day_number < 1:
        raise ValueError(f"day_number must be >= 1, got {day_number}")
    area = _require_area(basecamp_id)
    templates = _BASECAMP_DAYS[area.id]
    template = templates[(day_number - 1) % len(templates)]

    iso_date = (start_date + timedelta(days=day_number - 1)).isoformat() if start_date else None
    slots: list[ItinerarySlot] = []
    for idx, spec in enumerate(template.stops, start=1):
        place = PLACES_BY_ID[spec.place_id]
        rain_tag = place.rain_swap if (rain_backup and place.outdoor) else None
        slots.append(
            ItinerarySlot(
                slot_id=f"d{day_number}_{place.id}",
                anchor_ref=f"#{idx}",
                start=spec.start,
                duration_min=spec.duration_override or place.visit_min,
                title=place.name,
                kind=place.kind,
                place_id=None,
                lat=place.lat,
                lng=place.lng,
                opening=place.opening,
                transit_to_next_min=None,
                transit_mode=None,
                rain_swap=rain_tag,
                fixed_start=spec.fixed_start,
            )
        )

    return ItineraryDay(
        key=f"day_{day_number}",
        label=f"Day {day_number} · {template.theme}",
        date=iso_date,
        slots=slots,
    )


async def trip_plan(
    src: Sources,
    basecamp_id: str,
    days: int,
    start_date: date | None,
    rain_backup: bool,
) -> Built:
    """Build a multi-day Kyoto itinerary_timeline payload anchored on Day 1."""
    if days < 1:
        raise ValueError(f"days must be >= 1, got {days}")
    area = _require_area(basecamp_id)
    itinerary_days = [
        await day_plan(src, area.id, day_num, start_date, rain_backup)
        for day_num in range(1, days + 1)
    ]

    day_1 = itinerary_days[0]
    anchors = [
        VoiceAnchor(
            ref=slot.anchor_ref,
            entity_type="slot",
            entity_id=slot.slot_id,
            label=slot.title,
        )
        for slot in day_1.slots
    ]

    payload = validate_payload(
        "itinerary_timeline",
        ItineraryTimelinePayload(
            city="Kyoto",
            days=itinerary_days,
            active_day="day_1",
            issues=[],
        ).model_dump(mode="json"),
    )

    unit = "day" if days == 1 else "days"
    rain_note = " with indoor rain backups" if rain_backup else ""
    first_stop = day_1.slots[0]
    spoken = (
        f"Drafted {days} {unit} from {area.name}{rain_note}. "
        f"Day 1 has {len(day_1.slots)} stops starting at {first_stop.start} "
        f"with {first_stop.title}."
    )

    return Built(
        template="itinerary_timeline",
        title=f"Kyoto · {days} {unit} from {area.name}",
        glasses_chip=_chip(f"Kyoto · {days}d · {area.name}"),
        crumb="Day 1",
        anchors=anchors,
        payload=payload,
        spoken=spoken,
    )
