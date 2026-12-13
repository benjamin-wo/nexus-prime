"""Eval cases for the Stage (ADR 0007, decision 7): pointing, spoken edits and fast paths.

The utterances run against a made-up four-day Lisbon trip, opened the way production opens a
user's own trip (``stage_trips``), plus the demo's Kyoto moodboard and comparison screens. What
each case expects is written from what a person means, not from what the brain does today:
a miss is a finding, never a reason to edit the case.

Day 1 of the trip, for reading the cases (refs are #1 to #7 in this order):
Coffee at A Brasileira (09:00, fixed), Belem Tower, Jeronimos Monastery, Lunch at Time Out
Market (12:30, fixed), Check in: Casa Alfama (15:00, fixed), Alfama walk, Sunset at Miradouro
da Graca. Day 2: Pena Palace, Quinta da Regaleira, Lunch in Sintra, Moorish Castle, Coffee at
Piriquita. Day 3: Lisbon Oceanarium (10:00 to 12:30), Lunch at Cervejaria Ramiro (12:00, which
overlaps it), Gulbenkian Museum, Shopping on Rua Augusta. Day 4: Tile Museum, Coffee at Pasteis de
Nata, LX Factory, Farewell dinner at Taberna. The Kyoto moodboard: #1 Higashiyama, #2 Okazaki,
#3 Arashiyama, #4 Nakagyo; the comparison of #1 and #2.
"""

from dataclasses import dataclass
from typing import Any, Literal

Screen = Literal["itinerary", "moodboard", "comparison"]


@dataclass(frozen=True, slots=True)
class PointCase:
    """The anchors the first highlight of a turn should light, in the order spoken."""

    id: str
    say: str
    refs: tuple[str, ...]
    screen: Screen = "itinerary"
    day: int = 1  # the open day
    selected: str | None = None  # title fragment of the stop tapped just before speaking

    kind = "point"


@dataclass(frozen=True, slots=True)
class Add:
    start: str
    kind: str
    minutes: int


@dataclass(frozen=True, slots=True)
class EditCase:
    """A spoken edit, checked on the itinerary it leaves: ``order`` is the open day's stops
    (a title fragment each, ``*`` for a stop that was added) or None to leave the order open;
    ``adds`` the new stops; ``starts`` title fragment -> start time. Every other day must be
    untouched. ``call`` is a reference ``edit_day`` call that gives this result (None when the
    brain has no tool for it), used to check the case against the tools."""

    id: str
    say: str
    order: tuple[str, ...] | None
    adds: tuple[Add, ...] = ()
    starts: tuple[tuple[str, str], ...] = ()
    day: int = 1
    selected: str | None = None
    call: dict[str, Any] | None = None

    kind = "edit"


@dataclass(frozen=True, slots=True)
class Expect:
    template: str | None = None  # the template on screen afterwards
    city: str | None = None  # the itinerary's city
    day: str | None = None  # the open day's key
    nav: str | None = None  # a stage.nav action sent during the turn
    overlay: str | None = None  # a fragment of the confirm sheet's title
    order: tuple[str, ...] | None = None  # the open day's stops, a fragment each
    spoken: str | None = None  # a fragment of what was said


@dataclass(frozen=True, slots=True)
class FastCase:
    """An utterance that needs no model; passes only if nothing called one and ``expect`` holds."""

    id: str
    say: str
    expect: Expect
    before: tuple[str, ...] = ()  # earlier turns, to set the scene
    screen: Screen = "itinerary"

    kind = "fast"


StageCase = PointCase | EditCase | FastCase

BASE_DAY1 = (
    "Coffee", "Belem", "Jeronimos", "Lunch", "Check in", "Alfama walk", "Sunset",
)  # fmt: skip

POINT: list[PointCase] = []
EDIT: list[EditCase] = []
FAST: list[FastCase] = []


def _point(say: str, *refs: str, **kw: Any) -> None:
    POINT.append(PointCase(f"stage-point-{len(POINT) + 1:02d}", say, refs, **kw))


def _edit(
    say: str, order: tuple[str, ...] | None, call: dict[str, Any] | None = None, **kw: Any
) -> None:
    EDIT.append(EditCase(f"stage-edit-{len(EDIT) + 1:02d}", say, order, call=call, **kw))


def _fast(say: str, expect: Expect, **kw: Any) -> None:
    FAST.append(FastCase(f"stage-fast-{len(FAST) + 1:02d}", say, expect, **kw))


def _without(*gone: str) -> tuple[str, ...]:
    return tuple(t for t in BASE_DAY1 if t not in gone)


# --- Pointing: Lisbon, day 1 --------------------------------------------------------------
_point("#2", "#2")
_point("number three", "#3")
_point("what's #5?", "#5")
_point("show me #1 and #3", "#1", "#3")
_point("#3 and #1", "#3", "#1")
_point("number 2 and number 4", "#2", "#4")
_point("the first two", "#1", "#2")
_point("the first three", "#1", "#2", "#3")
_point("what's the second stop?", "#2")
_point("the third stop", "#3")
_point("tell me about the fifth stop", "#5")
_point("how long is the second stop", "#2")
_point("where is stop 6", "#6")
_point("the last one", "#7")
_point("the last stop", "#7")
_point("lunch", "#4")
_point("where's lunch?", "#4")
_point("when is lunch", "#4")
_point("Belem Tower", "#2")
_point("the monastery", "#3")
_point("Jeronimos", "#3")
_point("the Alfama walk", "#6")
_point("sunset", "#7")
_point("the coffee stop", "#1")
_point("what time is the Sunset at Miradouro da Graca", "#7")
_point("the hotel check-in", "#5")
_point("the hotel", "#5")
_point("this one", "#3", selected="Jeronimos")
_point("what's this?", "#6", selected="Alfama walk")
_point("move this one after lunch", "#2", "#4", selected="Belem")
_point("move #2 before lunch", "#2", "#4")
_point("swap #1 and #2", "#1", "#2")
_point("remove the last one", "#7")
_point("drop Belem Tower", "#2")
_point("move Jeronimos Monastery after the Alfama walk", "#3", "#6")
# --- Other days ---------------------------------------------------------------------------
_point("the first stop", "#1", day=3)
_point("lunch", "#2", day=3)
_point("the second stop", "#2", day=3)
_point("the oceanarium", "#1", day=3)
_point("the shopping stop", "#4", day=3)
_point("the museum", "#3", day=3)
_point("the first two", "#1", "#2", day=2)
_point("the Sintra lunch", "#3", day=2)
_point("the castle", "#4", day=2)
_point("the palace", "#1", day=2)
_point("dinner", "#4", day=4)
_point("the last one", "#4", day=4)
_point("#3", "#3", day=4)
# --- Should target nothing ----------------------------------------------------------------
_point("what's the weather like")
_point("#9")
_point("thanks")
_point("the fifteenth stop")
_point("breakfast")
_point("the spa")
# --- Kyoto moodboard and comparison -------------------------------------------------------
_point("compare #1 and #2", "#1", "#2", screen="moodboard")
_point("open number three", "#3", screen="moodboard")
_point("tell me more about Arashiyama", "#3", screen="moodboard")
_point("compare Okazaki and Higashiyama", "#2", "#1", screen="moodboard")
_point("what about #4", "#4", screen="moodboard")
_point("which one is quieter", screen="moodboard")
_point("open the first one", "#1", screen="comparison")
_point("tell me more about Okazaki", "#2", screen="comparison")
_point("which is better, #1 or #2", "#1", "#2", screen="comparison")

# --- Edits: Lisbon -------------------------------------------------------------------------
_P = "Alfama walk"
_S = "Sunset"
_edit(
    "move the Alfama walk before lunch",
    ("Coffee", "Belem", "Jeronimos", _P, "Lunch", "Check in", _S),
    {"move": {"slot": _P, "before": "Lunch"}},
)
_edit(
    "move Sunset at Miradouro da Graca before lunch",
    ("Coffee", "Belem", "Jeronimos", _S, "Lunch", "Check in", _P),
    {"move": {"slot": _S, "before": "Lunch"}},
)
_edit(
    "put the Alfama walk before the monastery",
    ("Coffee", "Belem", _P, "Jeronimos", "Lunch", "Check in", _S),
    {"move": {"slot": _P, "before": "Jeronimos"}},
)
_edit(
    "move Belem Tower after lunch",
    ("Coffee", "Jeronimos", "Lunch", "Belem", "Check in", _P, _S),
    {"move": {"slot": "Belem", "after": "Lunch"}},
)
_edit(
    "move the monastery after the Alfama walk",
    ("Coffee", "Belem", "Lunch", "Check in", _P, "Jeronimos", _S),
    {"move": {"slot": "Jeronimos", "after": _P}},
)
_edit(
    "move Sunset at Miradouro da Graca before the coffee",
    (_S, "Coffee", "Belem", "Jeronimos", "Lunch", "Check in", _P),
    {"move": {"slot": _S, "before": "Coffee"}},
)
_edit(
    "move the Alfama walk after the sunset",
    ("Coffee", "Belem", "Jeronimos", "Lunch", "Check in", _S, _P),
    {"move": {"slot": _P, "after": _S}},
)
_edit(
    "move this one after lunch",
    ("Coffee", "Jeronimos", "Lunch", "Belem", "Check in", _P, _S),
    {"move": {"slot": "Belem", "after": "Lunch"}},
    selected="Belem",
)
_edit(
    "move this before lunch",
    ("Coffee", "Belem", "Jeronimos", _S, "Lunch", "Check in", _P),
    {"move": {"slot": _S, "before": "Lunch"}},
    selected="Sunset",
)
_edit(
    "swap Belem Tower and the monastery",
    ("Coffee", "Jeronimos", "Belem", "Lunch", "Check in", _P, _S),
    {"move": {"slot": "Belem", "after": "Jeronimos"}},
)
_edit(
    "add a 90-minute reset at 3",
    ("Coffee", "Belem", "Jeronimos", "Lunch", "Check in", "*", _P, _S),
    {"add": {"title": "Reset", "start": "15:00", "duration_min": 90, "kind": "reset"}},
    adds=(Add("15:00", "reset", 90),),
)
_edit(
    "add a coffee break at 10:30 for 30 minutes",
    ("Coffee", "Belem", "*", "Jeronimos", "Lunch", "Check in", _P, _S),
    {"add": {"title": "Coffee break", "start": "10:30", "duration_min": 30, "kind": "cafe"}},
    adds=(Add("10:30", "cafe", 30),),
)
_edit(
    "add a 45 minute walk at 5pm",
    ("Coffee", "Belem", "Jeronimos", "Lunch", "Check in", _P, "*", _S),
    {"add": {"title": "Walk", "start": "17:00", "duration_min": 45, "kind": "walk"}},
    adds=(Add("17:00", "walk", 45),),
)
_edit(
    "add dinner at 7:30pm for 2 hours",
    ("Coffee", "Belem", "Jeronimos", "Lunch", "Check in", _P, _S, "*"),
    {"add": {"title": "Dinner", "start": "19:30", "duration_min": 120, "kind": "meal"}},
    adds=(Add("19:30", "meal", 120),),
)
_edit(
    "add a 60 minute shopping stop at 2pm",
    ("Coffee", "Belem", "Jeronimos", "Lunch", "*", "Check in", _P, _S),
    {"add": {"title": "Shopping", "start": "14:00", "duration_min": 60, "kind": "shopping"}},
    adds=(Add("14:00", "shopping", 60),),
)
_edit(
    "add a one hour rest at 4",
    ("Coffee", "Belem", "Jeronimos", "Lunch", "Check in", _P, "*", _S),
    {"add": {"title": "Rest", "start": "16:00", "duration_min": 60, "kind": "reset"}},
    adds=(Add("16:00", "reset", 60),),
)
_edit(
    "add a 2 hour museum visit at 2:30 pm",
    ("Coffee", "Belem", "Jeronimos", "Lunch", "*", "Check in", _P, _S),
    {"add": {"title": "Museum visit", "start": "14:30", "duration_min": 120, "kind": "sight"}},
    adds=(Add("14:30", "sight", 120),),
)
_edit(
    "remove the Alfama walk",
    _without("Alfama walk"),
    {"remove": _P},
)
_edit("drop Belem Tower", _without("Belem"), {"remove": "Belem"})
_edit("delete the sunset stop", _without("Sunset"), {"remove": _S})
_edit("remove this one", _without("Jeronimos"), {"remove": "Jeronimos"}, selected="Jeronimos")
_edit("remove the last stop", _without("Sunset"), {"remove": _S})
_edit("take out the second stop", _without("Belem"), {"remove": "Belem"})
_edit(
    "move the Alfama walk before lunch and add a 90-minute reset at 3",
    ("Coffee", "Belem", "Jeronimos", _P, "Lunch", "Check in", "*", _S),
    {
        "move": {"slot": _P, "before": "Lunch"},
        "add": {"title": "Reset", "start": "15:00", "duration_min": 90, "kind": "reset"},
    },
    adds=(Add("15:00", "reset", 90),),
)
_edit(
    "remove Belem Tower and add a 30 minute coffee at 4pm",
    ("Coffee", "Jeronimos", "Lunch", "Check in", _P, "*", _S),
    {
        "remove": "Belem",
        "add": {"title": "Coffee", "start": "16:00", "duration_min": 30, "kind": "cafe"},
    },
    adds=(Add("16:00", "cafe", 30),),
)
_edit(
    "move Sunset before lunch and remove the Alfama walk",
    ("Coffee", "Belem", "Jeronimos", _S, "Lunch", "Check in"),
    {"remove": _P, "move": {"slot": _S, "before": "Lunch"}},
)
_edit(
    "add a 60-minute reset at 2pm and remove Belem Tower",
    ("Coffee", "Jeronimos", "Lunch", "*", "Check in", _P, _S),
    {
        "remove": "Belem",
        "add": {"title": "Reset", "start": "14:00", "duration_min": 60, "kind": "reset"},
    },
    adds=(Add("14:00", "reset", 60),),
)
_edit(
    "move the Alfama walk to 4 pm",
    None,
    {"move": {"slot": _P, "at": "16:00"}},
    starts=((_P, "16:00"),),
)
_edit(
    "move Belem Tower to 2 pm",
    None,
    {"move": {"slot": "Belem", "at": "14:00"}},
    starts=(("Belem", "14:00"),),
)
_edit(
    "push the sunset to 7 pm",
    None,
    {"move": {"slot": _S, "at": "19:00"}},
    starts=((_S, "19:00"),),
)
# The overlap on day 3 (lunch at 12:00 while the oceanarium runs to 12:30) has a suggested fix.
_FIX3 = ("Oceanarium", "Lunch", "Gulbenkian", "Shopping")
_edit("apply the suggested fix", _FIX3, starts=(("Lunch", "12:45"),), day=3)
_edit("fix the overlap with lunch", _FIX3, starts=(("Lunch", "12:45"),), day=3)
_edit("can you fix that conflict", _FIX3, starts=(("Lunch", "12:45"),), day=3)
# Nothing to change: an unknown stop leaves the day as it is.
_edit("move the spa before lunch", BASE_DAY1, {})
_edit("remove the ferry ride", BASE_DAY1, {})
_edit(
    "move the Moorish Castle before lunch",
    ("Pena", "Quinta", "Moorish", "Lunch", "Coffee"),
    {"move": {"slot": "Moorish", "before": "Lunch"}},
    day=2,
)
_edit(
    "add a 60 minute reset at 1 pm",
    ("Tile", "Coffee", "LX", "*", "Farewell"),
    {"add": {"title": "Reset", "start": "13:00", "duration_min": 60, "kind": "reset"}},
    adds=(Add("13:00", "reset", 60),),
    day=4,
)
_edit(
    "remove the shopping stop",
    ("Oceanarium", "Lunch", "Gulbenkian"),
    {"remove": "Shopping"},
    day=3,
)
_edit(
    "move the Pena Palace after the coffee",
    ("Quinta", "Lunch", "Moorish", "Coffee", "Pena"),
    {"move": {"slot": "Pena", "after": "Coffee"}},
    day=2,
)
_edit(
    "add a 20 minute coffee at 11:30 am",
    ("Pena", "Quinta", "*", "Lunch", "Moorish", "Coffee"),
    {"add": {"title": "Coffee", "start": "11:30", "duration_min": 20, "kind": "cafe"}},
    adds=(Add("11:30", "cafe", 20),),
    day=2,
)
# A time asked for in words no fast path reads: the model has to use the time itself.
_edit(
    "can we do Belem Tower at 2 pm instead",
    None,
    {"move": {"slot": "Belem", "at": "14:00"}},
    starts=(("Belem", "14:00"),),
)
_edit(
    "I'd rather have the sunset at half past seven in the evening",
    None,
    {"move": {"slot": _S, "at": "19:30"}},
    starts=((_S, "19:30"),),
)

# --- Fast paths ---------------------------------------------------------------------------
_MOVED = ("Coffee", "Belem", "Jeronimos", _P, "Lunch", "Check in", _S)
_fast("undo", Expect(order=BASE_DAY1), before=("move the Alfama walk before lunch",))
_fast("undo that", Expect(order=BASE_DAY1), before=("move the Alfama walk before lunch",))
_fast("go back", Expect(template="visual_moodboard"), screen="comparison")
_fast("go back to the moodboard", Expect(template="visual_moodboard"), screen="comparison")
_fast("show day 2", Expect(day="day_2", nav="switch_tab"))
_fast("go to day three", Expect(day="day_3", nav="switch_tab"))
_fast("day 4", Expect(day="day_4", nav="switch_tab"))
_fast("show recent screens", Expect(nav="open_stack"))
_fast("show me my recent screens", Expect(nav="open_stack"))
_fast("save this as Lisbon May", Expect(overlay="Lisbon May"))
_fast("save as my lisbon draft", Expect(overlay="Lisbon draft"))
_fast("open my Porto trip", Expect(template="itinerary_timeline", city="Porto"))
_fast("open my Lisbon trip", Expect(template="itinerary_timeline", city="Lisbon"))
_fast("open trip 2", Expect(template="itinerary_timeline", city="Porto"))
_fast("show my trips", Expect(spoken="Porto"))
_fast("move the Alfama walk before lunch", Expect(order=_MOVED))

CASES: list[StageCase] = [*POINT, *EDIT, *FAST]
# The turns whose spoken reply goes through the real text-to-speech (first audio, ~10 turns).
AUDIO = frozenset(
    {
        "stage-point-09",  # what's the second stop?  (answered from the screen, no filler)
        "stage-point-17",  # where's lunch?
        "stage-edit-01",  # a sure edit: the filler, then the reply
        "stage-edit-11",
        "stage-edit-24",  # combined edit
        "stage-edit-28",  # a sure move to a time
        "stage-fast-01",  # undo, after an edit
        "stage-fast-05",  # show day 2
        "stage-fast-10",  # save this as ...  (the filler "Saving your draft.")
        "stage-fast-12",  # open my Porto trip
    }
)


def pick(prefixes: list[str]) -> list[StageCase]:
    """The cases whose id starts with one of ``prefixes`` (all when there are none)."""
    return [c for c in CASES if not prefixes or any(c.id.startswith(p) for p in prefixes)]


def describe(case: StageCase) -> str:
    """One line for ``--dry-run``: the utterance and what it expects."""
    if isinstance(case, PointCase):
        wanted = ", ".join(case.refs) or "nothing"
        where = f"{case.screen} day {case.day}" if case.screen == "itinerary" else case.screen
        tap = f", tapped {case.selected}" if case.selected else ""
        return f"{case.id} [stage/point]: {case.say!r} -> {wanted} ({where}{tap})"
    if isinstance(case, EditCase):
        wanted = " > ".join(case.order) if case.order is not None else "order open"
        extra = "".join(f"; +{a.minutes}min {a.kind} at {a.start}" for a in case.adds)
        extra += "".join(f"; {t} at {s}" for t, s in case.starts)
        return f"{case.id} [stage/edit]: {case.say!r} -> day {case.day}: {wanted}{extra}"
    shown = {k: v for k, v in vars_of(case.expect).items() if v is not None}
    return f"{case.id} [stage/fast]: {case.say!r} -> no model call; {shown}"


def vars_of(expect: Expect) -> dict[str, Any]:
    return {
        f: getattr(expect, f)
        for f in ("template", "city", "day", "nav", "overlay", "order", "spoken")
    }
