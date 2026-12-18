"""Directions between two places: the options Google's Routes API gives for getting
there, and the rules for reading them. Pure data and checks, no I/O.

A public transport option is a list of steps: walks and rides (a bus, a train). Names of
stops and lines are other people's text: they're cleaned here and shown to the model as
quoted data only. Times come from the timetable, not from live arrivals.
"""

import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from nexus.domain.places import Place, metres_between, quoted
from nexus.domain.whereabouts import city_name

MAX_OPTIONS = 3
MAX_STOP = 80
MAX_LINE = 40
MAX_HEADSIGN = 80
# Two equally good matches this far apart are different places (two branches, two towns).
FAR_APART = 2000.0
MAX_CANDIDATES = 3

_VEHICLES = {
    "BUS": "bus",
    "INTERCITY_BUS": "bus",
    "TROLLEYBUS": "trolleybus",
    "SUBWAY": "subway",
    "METRO_RAIL": "metro",
    "HEAVY_RAIL": "train",
    "COMMUTER_TRAIN": "train",
    "HIGH_SPEED_TRAIN": "train",
    "LONG_DISTANCE_TRAIN": "train",
    "RAIL": "train",
    "MONORAIL": "monorail",
    "LIGHT_RAIL": "light rail",
    "TRAM": "tram",
    "FERRY": "ferry",
    "CABLE_CAR": "cable car",
    "GONDOLA_LIFT": "gondola",
    "FUNICULAR": "funicular",
    "SHARE_TAXI": "shared taxi",
}
_HERE = frozenset({"home", "my home", "my place", "work", "my work", "office", "my office"})
_FILLER = frozenset({"the", "a", "an", "of", "at", "in", "near", "to", "from", "and"})


def vehicle_name(kind: object) -> str:
    """What to call a vehicle type Google names ("BUS", "HEAVY_RAIL")."""
    return _VEHICLES.get(str(kind or "").upper(), "transit")


@dataclass(frozen=True, slots=True)
class Walk:
    seconds: int


@dataclass(frozen=True, slots=True)
class Ride:
    """One bus or train ride, from the stop boarded to the stop got off at."""

    vehicle: str  # "bus", "subway", "train"
    line: str  # "65", "CC", "Circle Line"
    headsign: str | None  # where it's heading, as the vehicle shows it
    board: str
    alight: str
    stops: int | None
    departs: datetime | None  # timetable time at the stop boarded (UTC)
    arrives: datetime | None
    seconds: int


type Step = Walk | Ride


@dataclass(frozen=True, slots=True)
class Option:
    """One way of getting there. Walking and driving have no steps, only a time."""

    seconds: int
    metres: int
    steps: tuple[Step, ...] = ()
    fare: str | None = None  # as Google words it ("SGD 1.50"), when it gives one

    @property
    def rides(self) -> tuple[Ride, ...]:
        return tuple(s for s in self.steps if isinstance(s, Ride))

    @property
    def lines(self) -> tuple[tuple[str, str], ...]:
        """The vehicles and lines taken, in order: what makes one option the same as another."""
        return tuple((r.vehicle, r.line) for r in self.rides)


def name_of(value: object, limit: int) -> str | None:
    """A stop, line or sign from outside: one clean line, no angle brackets."""
    return quoted(value, limit)


def merge_walks(steps: list[Step]) -> tuple[Step, ...]:
    """The steps with walks that follow one another made into one."""
    merged: list[Step] = []
    for step in steps:
        if isinstance(step, Walk) and merged and isinstance(merged[-1], Walk):
            merged[-1] = Walk(merged[-1].seconds + step.seconds)
        else:
            merged.append(step)
    return tuple(merged)


def distinct(options: list[Option], cap: int = MAX_OPTIONS) -> list[Option]:
    """Up to ``cap`` options in Google's order, dropping any that takes the same lines as
    an earlier one."""
    kept: list[Option] = []
    seen: set[tuple[tuple[str, str], ...]] = set()
    for option in options:
        if option.lines in seen:
            continue
        seen.add(option.lines)
        kept.append(option)
        if len(kept) == cap:
            break
    return kept


# --- resolving what the user said to a place ---------------------------------------------


def names_here(text: str) -> bool:
    """Whether the text is "home" or "work": somewhere only the user's memory knows."""
    return " ".join(text.casefold().split()) in _HERE


def with_city(text: str, zone: str) -> str:
    """The text with the city of the user's time zone added when it names no city: a
    comma already says where ("Bishan MRT, Singapore"), and so does the city's name. A zone
    that isn't a city (UTC) adds nothing."""
    text = " ".join(text.split())
    city = city_name(zone) if "/" in zone else ""
    if not city or "," in text or city.casefold() in text.casefold():
        return text
    return f"{text}, {city}"


def _fold(text: str) -> str:
    plain = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in plain if not unicodedata.combining(c))


def _words(text: str) -> list[str]:
    place = text.split(",")[0]  # what follows a comma is where it is, not what it is
    cleaned = "".join(c if c.isalnum() else " " for c in _fold(place))
    return [w for w in cleaned.split() if w not in _FILLER]


def _score(words: list[str], name: str) -> float:
    folded = _fold(name)
    return sum(w in folded for w in words) / len(words) if words else 0.0


def _exact(text: str, found: list[Place]) -> list[Place]:
    """The results called just what the user said, word for word."""
    words = _words(text)
    return [p for p in found if words and _words(p.name) == words]


def best_match(text: str, found: list[Place]) -> Place:
    """The result to use when it's clear: one with exactly that name, else Google's first."""
    return (_exact(text, found) or found)[0]


def unclear(text: str, found: list[Place]) -> list[Place]:
    """The few places to ask the user to choose between, or none when the best match is
    clear. It's unclear when several results match the words of what was said equally
    well and the best of them aren't in one place (more than ``FAR_APART`` metres from the
    first): "Starbucks" is, "Bishan MRT" isn't. A result with exactly the name said beats
    one that only contains it: "Shibuya Station" isn't "Shibuya Gaming Station"."""
    words = _words(text)
    if len(found) < 2 or not words:
        return []
    scores = [_score(words, p.name) for p in found]
    best = max(scores)
    top = _exact(text, found) or [p for p, s in zip(found, scores, strict=True) if s == best]
    first = top[0]
    far = [
        p
        for p in top[1:]
        if first.location is not None
        and p.location is not None
        and metres_between(first.location, p.location) > FAR_APART
    ]
    return [first, *far][:MAX_CANDIDATES] if far else []


# --- telling the model -------------------------------------------------------------------


def minutes(seconds: int) -> str:
    total = max(1, round(seconds / 60))
    hours, rest = divmod(total, 60)
    if hours and rest:
        return f"{hours} h {rest} min"
    return f"{hours} h" if hours else f"{rest} min"


def when_text(moment: datetime, zone: ZoneInfo, today: date) -> str:
    """A time of day in the zone, with the day when it isn't today."""
    local = moment.astimezone(zone)
    if local.date() == today:
        return f"{local:%H:%M}"
    return f"{local:%a} {local.day} {local:%b %H:%M}"


def describe_step(step: Step, zone: ZoneInfo, today: date) -> str:
    if isinstance(step, Walk):
        return f"walk {minutes(step.seconds)}"
    text = f"{step.vehicle} {step.line}"
    if step.headsign:
        text += f" towards {step.headsign}"
    text += f" from {step.board} to {step.alight}"
    if step.stops:
        text += f", {step.stops} stop{'s' if step.stops != 1 else ''}"
    if step.departs:
        text += f", leaves {when_text(step.departs, zone, today)}"
    return text


def describe_option(option: Option, number: int, zone: ZoneInfo, today: date) -> list[str]:
    """For the model: one option's time, steps and changes, and the fare when there is one."""
    head = f"Option {number}: {minutes(option.seconds)}"
    if not option.steps and option.metres:
        head += f", {option.metres / 1000:.1f} km"
    changes = len(option.rides) - 1
    if changes > 0:
        head += f", {changes} change{'s' if changes != 1 else ''}"
    lines = [head, *(f"- {describe_step(s, zone, today)}" for s in option.steps)]
    if option.fare:
        lines.append(f"- fare {option.fare}")
    return lines
