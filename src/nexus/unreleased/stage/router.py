"""The offline router: the demo's six storyboard beats from keyword rules, with no model.

``FallbackRouter`` reads the utterance with the same helpers as the brain's lock-on step
(``intent.py``) and calls the same tools with sensible defaults, so the screens it produces are
exactly what the model would have produced. The brain uses it whenever the model is missing,
errors or times out before doing anything.
"""

import re
from collections.abc import Callable
from datetime import date
from typing import Any

from nexus.unreleased.stage.actions import pin_screen, screen_subject
from nexus.unreleased.stage.builders import find_area
from nexus.unreleased.stage.fixtures import AREAS_BY_ID
from nexus.unreleased.stage.intent import (
    detect_kind,
    find_refs,
    normalise_title,
    parse_fast,
)
from nexus.unreleased.stage.ops import StageOps, ordinal_ref, parse_ref
from nexus.unreleased.stage.schemas import ItineraryTimelinePayload, PlanKind
from nexus.unreleased.stage.tools import (
    AddArgs,
    CompareAreasArgs,
    EditDayArgs,
    MoveArgs,
    OpenAreaArgs,
    PlanTripArgs,
    Result,
    SaveDraftArgs,
    ShowAreasArgs,
    StageTools,
    resolve_slot,
)
from nexus.unreleased.stage.trip_saver import late_march

NOT_UNDERSTOOD = "Sorry, I didn't catch that. Try asking for Kyoto areas, a comparison, or Day 1."
_PRONOUNS = {"it", "this", "that", "this one", "that one", "this stop", "that stop", "this place"}
_MOVE_RE = re.compile(
    r"\bmove\s+(?P<what>.+?)\s+(?P<dir>before|after|above|below|ahead of)\s+"
    r"(?P<where>.+?)(?=\s+(?:and|then)\b|[.,!?;]|$)",
    re.IGNORECASE,
)
# "move the old town walk to 4pm", "push the sunset back to 19:30", "shift lunch to noon".
_MOVE_AT_RE = re.compile(
    r"\b(?:move|push|shift)\s+(?P<what>(?:(?!\b(?:before|after|and|then)\b)[^.,!?;])+?)"
    r"(?:\s+(?:back|up|forward|out))?\s+to\s+"
    r"(?:(?P<noon>noon|midday)|(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ap>a\.?m\.?|p\.?m\.?)?)"
    r"(?![\w:])(?!\s*(?:min|hour|hr|day))",
    re.IGNORECASE,
)
# What may follow a spelled-out time for the edit to be sure: nothing, or another plain edit.
_AFTER_TIME_RE = re.compile(
    r"^\s*(?:please)?[\s.!?]*$|^\s*,?\s*(?:and|then)\s+(?:then\s+)?(?:add|remove|delete|drop)\b",
    re.IGNORECASE,
)
_REMOVE_RE = re.compile(
    r"\b(?:remove|delete|drop)\s+(?P<what>.+?)(?=\s+(?:and|then)\b|[.,!?;]|$)", re.IGNORECASE
)
_ADD_RE = re.compile(r"\badd\b(?P<rest>.*)$", re.IGNORECASE)
_DURATION_RE = re.compile(r"(\d+)\s*-?\s*(min(?:ute)?s?|hours?|hrs?)\b", re.IGNORECASE)
_TIME_RE = re.compile(
    r"\b(?:at|around)\s+(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)?(?!\w)", re.IGNORECASE
)
_DAYS_RE = re.compile(r"\b(\d{1,2}|one|two|three|four|five|six|seven)[\s-]+days?\b", re.IGNORECASE)
_FILLER_WORDS = {"a", "an", "the", "another", "break", "stop", "stop:", "for", "of", "to", "my"}
_KINDS: tuple[tuple[tuple[str, ...], PlanKind], ...] = (
    (("reset", "rest", "nap", "downtime", "hotel"), "reset"),
    (("coffee", "cafe", "café", "espresso"), "cafe"),
    (("lunch", "dinner", "breakfast", "brunch", "meal", "eat"), "meal"),
    (("walk", "stroll"), "walk"),
    (("shop", "shopping", "market"), "shopping"),
)
_CRITERIA = {
    "transit": "transit",
    "crowd": "crowds",
    "coffee": "coffee",
    "walk": "walkable",
}


def _is_ordinal(ref: str) -> bool:
    """ "the second stop" names a stop by place in the list: left to the model, not guessed."""
    return ordinal_ref(ref) is not None


def parse_time(hour: int, minute: int, meridiem: str | None) -> str | None:
    """ "3" -> "15:00" (small hours mean afternoon), "3 am" -> "03:00"; None if out of range."""
    if not (0 <= minute <= 59) or not (0 <= hour <= 23):
        return None
    flag = (meridiem or "").replace(".", "").casefold()
    if flag == "pm":
        hour = hour % 12 + 12
    elif flag == "am":
        hour %= 12
    elif 1 <= hour <= 7:
        hour += 12
    return f"{hour:02d}:{minute:02d}"


def parse_move_at(text: str) -> tuple[str, str, bool] | None:
    """ "move the walk to 4pm" -> ("the walk", "16:00", True). The flag says nothing had to be
    guessed: "to 8" could be morning or evening, and "to 4pm tomorrow" asks for more."""
    match = _MOVE_AT_RE.search(text)
    if match is None:
        return None
    if match.group("noon"):
        at: str | None = "12:00"
        clear = True
    else:
        hour = int(match.group("h"))
        at = parse_time(hour, int(match.group("m") or 0), match.group("ap"))
        clear = match.group("ap") is not None or hour >= 12 or 1 <= hour <= 5
    if at is None:
        return None
    alone = _AFTER_TIME_RE.match(text[match.end() :]) is not None
    first = _MOVE_RE.search(text) is None and _ADD_RE.search(text[: match.start()]) is None
    return match.group("what").strip(), at, clear and alone and first


def parse_add(text: str) -> AddArgs | None:
    """ "add a 90-minute reset at 3" -> a 90-minute Reset at 15:00; None without a time."""
    match = _ADD_RE.search(text)
    if match is None:
        return None
    rest = match.group("rest")
    time_match = _TIME_RE.search(rest)
    if time_match is None:
        return None
    start = parse_time(int(time_match.group(1)), int(time_match.group(2) or 0), time_match.group(3))
    if start is None:
        return None
    minutes = 60
    duration = _DURATION_RE.search(rest)
    if duration is not None:
        minutes = int(duration.group(1)) * (60 if duration.group(2).casefold()[0] == "h" else 1)
    words_text = _TIME_RE.sub(" ", _DURATION_RE.sub(" ", rest))
    words = [
        w for w in re.findall(r"[\w'\u2019-]+", words_text) if w.casefold() not in _FILLER_WORDS
    ]
    joined = " ".join(words).strip()
    title = joined[:1].upper() + joined[1:] or "Break"
    folded = title.casefold()
    kind: PlanKind = next((k for names, k in _KINDS if any(n in folded for n in names)), "sight")
    return AddArgs(title=title, start=start, duration_min=min(max(minutes, 5), 600), kind=kind)


def plan_args(text: str, today: date, *, rain_backup: bool) -> PlanTripArgs:
    """plan_trip arguments from the words: "3 days", "late March" (default 4 days)."""
    days_match = _DAYS_RE.search(text)
    days = parse_ref(days_match.group(1).casefold()) if days_match is not None else None
    start = late_march(today).isoformat() if "late march" in text.casefold() else None
    return PlanTripArgs(days=min(days or 4, 7), rain_backup=rain_backup, start_date=start)


class FallbackRouter:
    """Keyword rules over the storyboard's beats; ``run`` returns the line to speak."""

    def __init__(self, tools: StageTools, today: Callable[[], date]) -> None:
        self._tools = tools
        self._today = today

    async def run(self, text: str, ops: StageOps) -> str:
        screen = await ops.active()
        template = screen.template if screen is not None else None
        kind = detect_kind(text, template)
        if kind == "save":
            fast = parse_fast(text)
            title = normalise_title(fast.arg or "") if fast is not None else normalise_title("")
            return self._speech(await self._tools.save_draft(ops, SaveDraftArgs(title=title)))
        if kind == "edit":
            return await self._edit(text, ops) or NOT_UNDERSTOOD
        anchors = screen.anchors if screen is not None else []
        refs = find_refs(text, anchors, await ops.selected())
        if kind == "compare":
            if len(refs) < 2:
                return "Which two areas should I compare? Say a pair, like number one and two."
            criteria = [name for key, name in _CRITERIA.items() if key in text.casefold()]
            return self._speech(
                await self._tools.compare_areas(ops, CompareAreasArgs(refs=refs, criteria=criteria))
            )
        if kind == "open":
            ref = refs[0] if refs else None
            return self._speech(
                await self._tools.open_area(ops, OpenAreaArgs(ref=ref, question=text))
            )
        if kind == "plan":
            return await self._plan(text, ops)
        if kind == "research":
            return self._speech(
                await self._tools.show_areas(ops, ShowAreasArgs(city="Kyoto", wants=[text]))
            )
        return NOT_UNDERSTOOD

    async def _plan(self, text: str, ops: StageOps) -> str:
        screen = await ops.active()
        named = find_area(text)
        if screen is not None and screen.template == "deep_dive_reader":
            subject = find_area(screen_subject(screen))
            if ops.basecamp is None and (named is None or named == subject):
                await pin_screen(ops, screen, pinned=True)
        if named is not None and (ops.basecamp is None or find_area(ops.basecamp) != named):
            ops.basecamp = AREAS_BY_ID[named].name
        if ops.basecamp is None:
            return "Which area should be your basecamp? Open one and tap Pin."
        args = plan_args(text, self._today(), rain_backup=True)
        return self._speech(await self._tools.plan_trip(ops, args))

    async def sure_edit(self, text: str, ops: StageOps) -> str | None:
        """Run an edit whose every part is spelled out ("move X before lunch", "add ... at 3").

        None, with nothing changed, when anything needs guessing (a pronoun, an unknown stop):
        that one is left to the model.
        """
        screen = await ops.active()
        if screen is None or screen.template != "itinerary_timeline":
            return None
        if detect_kind(text, screen.template) != "edit":
            return None
        return await self._edit(text, ops, sure=True)

    async def _edit(self, text: str, ops: StageOps, *, sure: bool = False) -> str | None:
        screen = await ops.active()
        if screen is None or screen.template != "itinerary_timeline":
            return "There's no itinerary on screen to edit yet."
        itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
        day = next((d for d in itinerary.days if d.key == itinerary.active_day), itinerary.days[0])
        selected = await ops.selected()
        selected_title = (
            selected.label if selected is not None and selected.entity_type == "slot" else None
        )
        move: MoveArgs | None = None
        timed = parse_move_at(text)
        moved = _MOVE_RE.search(text) if timed is None else None
        if timed is not None:
            what, at, clear = timed
            named = selected_title if what.casefold() in _PRONOUNS else what
            if sure and (
                not clear
                or what.casefold() in _PRONOUNS
                or _is_ordinal(what)
                or resolve_slot(day, what) is None
            ):
                return None
            if named is not None:
                move = MoveArgs(slot=named, at=at)
        if moved is not None:
            what = moved.group("what").strip()
            where = moved.group("where").strip()
            before = moved.group("dir").casefold() in ("before", "above", "ahead of")
            slot_ref: str | None = what
            if what.casefold() in _PRONOUNS:
                if sure:
                    return None
                slot_ref = selected_title
                if slot_ref is None:
                    # No tap to go on: the stop right after the meal is the one being pulled up.
                    meal = next((i for i, s in enumerate(day.slots) if s.kind == "meal"), None)
                    if meal is not None and meal + 1 < len(day.slots):
                        slot_ref = day.slots[meal + 1].title
            # A stop already right before the target stays put: the move is then a no-op.
            if sure and (
                slot_ref is None
                or _is_ordinal(slot_ref)
                or _is_ordinal(where)
                or resolve_slot(day, slot_ref) is None
                or resolve_slot(day, where) is None
            ):
                return None
            if slot_ref is not None:
                move = MoveArgs(
                    slot=slot_ref, before=where if before else None, after=None if before else where
                )
        add = parse_add(text)
        if sure and add is not None and _DURATION_RE.search(text) is None:
            return None  # no length spoken: let the model choose one
        remove: str | None = None
        removed = _REMOVE_RE.search(text)
        if removed is not None:
            what = removed.group("what").strip()
            remove = selected_title if what.casefold() in _PRONOUNS else what
            if remove is not None and (
                resolve_slot(day, remove) is None or (sure and _is_ordinal(remove))
            ):
                remove = None
                if sure:
                    return None
        if sure and move is None and add is None and remove is None:
            return None
        if move is None and add is None and remove is None:
            return "What should I change? For example, move a stop before lunch."
        result = await self._tools.edit_day(
            ops, EditDayArgs(day=None, move=move, add=add, remove=remove)
        )
        return self._speech(result)

    @staticmethod
    def _speech(result: Result) -> str:
        spoken: Any = result.get("spoken")
        if isinstance(spoken, str) and spoken:
            return spoken
        error = str(result.get("error", "")).split(";")[0].strip()
        if result.get("already_said"):
            return ""
        return f"Sorry, {error}." if error else NOT_UNDERSTOOD
