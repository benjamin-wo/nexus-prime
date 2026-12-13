"""The Stage brain's tools: what the model can do to the Stage, and what the offline router does.

Each tool takes a Pydantic argument model, changes the Stage only through ``StageOps`` and
returns a short JSON-able result for the model: the builder's ``spoken`` summary plus the key
figures, so its final reply is grounded in what the tool returned. The model passes refs and
labels ("#2", "Okazaki", "lunch"), never ids; they are resolved here, server-side, and an unknown
ref comes back as ``{"error": ...}`` listing the valid ones so the model can correct itself.
"""

import logging
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from nexus.agent.tools.core import inline_refs
from nexus.domain.ledger import UserId
from nexus.unreleased.stage import trip_tools
from nexus.unreleased.stage.actions import changed_refs, pin_area, switch_day
from nexus.unreleased.stage.builders import (
    Sources,
    area_reader,
    areas_moodboard,
    compare_areas,
    find_area,
    trip_plan,
)
from nexus.unreleased.stage.feasibility import (
    LegTime,
    add_slot,
    check_day,
    check_trip,
    move_slot,
    retime_slot,
)
from nexus.unreleased.stage.fixtures import AREAS, AREAS_BY_ID
from nexus.unreleased.stage.intent import find_recent, normalise_title, screen_name
from nexus.unreleased.stage.ops import StageOps, match_anchor, new_screen, parse_ref
from nexus.unreleased.stage.schemas import (
    ItineraryDay,
    ItinerarySlot,
    ItineraryTimelinePayload,
    PlanKind,
    StageScreen,
    VoiceAnchor,
)

log = logging.getLogger(__name__)

type Result = dict[str, Any]

_MEALS = ("lunch", "dinner", "breakfast", "brunch")
_HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"
_JOURNEYS = ("flight", "train")


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ShowAreasArgs(ToolArgs):
    city: str = Field(default="Kyoto", description="The city; this demo covers Kyoto")
    wants: list[str] = Field(
        default_factory=list,
        description="What the user wants, in their words: quiet mornings, great coffee",
    )


class CompareAreasArgs(ToolArgs):
    refs: list[str] = Field(
        min_length=2, max_length=3, description="Two or three area refs on screen: #1, #2, Okazaki"
    )
    criteria: list[str] = Field(default_factory=list, description="transit, crowds, coffee")


class OpenAreaArgs(ToolArgs):
    ref: str | None = Field(
        default=None, description="The area to open; omit for the one the user just tapped"
    )
    question: str | None = Field(default=None, description="What they want to know about it")


class PlanTripArgs(ToolArgs):
    days: int = Field(default=4, ge=1, le=7)
    rain_backup: bool = Field(default=True, description="Add indoor swaps for outdoor stops")
    start_date: str | None = Field(default=None, description="ISO date of day 1, if known")
    basecamp: str | None = Field(
        default=None,
        description="Area to pin as basecamp first (ref or name): use it for 'lock in Okazaki'",
    )


class MoveArgs(ToolArgs):
    slot: str = Field(description="The stop to move: a ref like #5 or its name")
    before: str | None = Field(default=None, description="Put it before this stop (ref or name)")
    after: str | None = Field(default=None, description="Put it after this stop (ref or name)")
    at: str | None = Field(
        default=None,
        pattern=_HHMM,
        description="Start it at exactly this time, 24-hour HH:MM: use it whenever the user "
        "names a time ('move it to 4pm'); leave before and after out",
    )


class AddArgs(ToolArgs):
    title: str
    start: str = Field(pattern=_HHMM, description="24-hour HH:MM")
    duration_min: int = Field(ge=5, le=600)
    kind: PlanKind = "sight"


class EditDayArgs(ToolArgs):
    day: int | None = Field(default=None, ge=1, le=14, description="Day number; omit for open day")
    move: MoveArgs | None = None
    add: AddArgs | None = None
    remove: str | None = Field(default=None, description="The stop to remove: ref or name")


class NavigateArgs(ToolArgs):
    action: Literal["recall", "switch_tab", "open_stack"]
    target: str | None = Field(
        default=None,
        description="recall: which screen (comparison, moodboard, a crumb); switch_tab: Day 2",
    )


class SaveDraftArgs(ToolArgs):
    title: str = Field(min_length=1, max_length=80, description="Kyoto March draft")


class OpenTripArgs(ToolArgs):
    trip: str = Field(
        min_length=1,
        max_length=80,
        description="One of the user's trips by name or number: Tokyo, 2, next",
    )


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    args: type[ToolArgs]

    def schema(self) -> dict[str, Any]:
        params = inline_refs(self.args.model_json_schema())
        return {
            "type": "function",
            "function": {"name": self.name, "description": self.description, "parameters": params},
        }


SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        "show_areas",
        "Show the Kyoto area moodboard (#1 to #4). Use for the first research request.",
        ShowAreasArgs,
    ),
    ToolSpec(
        "compare_areas",
        "Compare two or three areas shown on screen side by side for a basecamp.",
        CompareAreasArgs,
    ),
    ToolSpec(
        "open_area",
        "Open one area's deep dive. Omit ref to open the area the user just tapped.",
        OpenAreaArgs,
    ),
    ToolSpec(
        "plan_trip",
        "Sketch the day-by-day itinerary from the user's pinned basecamp, with a feasibility "
        "check. Needs a pinned basecamp: pass basecamp (ref or name) to pin it first, e.g. when "
        "the user says 'lock Okazaki in and sketch Day 1'.",
        PlanTripArgs,
    ),
    ToolSpec(
        "edit_day",
        "Edit one day of the itinerary on screen: move a stop to a time, or before or after "
        "another, add a stop at a time, or remove one. The schedule is re-checked and conflicts "
        "reported.",
        EditDayArgs,
    ),
    ToolSpec(
        "navigate",
        "Go back to a recent screen (recall), switch the day tab, or open the recent screens.",
        NavigateArgs,
    ),
    ToolSpec(
        "save_draft",
        "Open the confirm sheet to save the itinerary on screen as a trip draft. Saving always "
        "makes a NEW trip; the user's own trip is never changed.",
        SaveDraftArgs,
    ),
    ToolSpec(
        "open_trip_itinerary",
        "Open one of the user's own trips as an itinerary on the stage: its real stops and "
        "times. Pass the trip's name or number from <trips>. Use it for 'open my Tokyo trip'.",
        OpenTripArgs,
    ),
)


def _error(message: str) -> Result:
    return {"error": message}


def _valid_refs(anchors: list[VoiceAnchor]) -> str:
    return ", ".join(f"{a.ref} {a.label}" for a in anchors) or "none"


def _area_id(anchor: VoiceAnchor) -> str | None:
    if anchor.entity_type != "area":
        return None
    return anchor.entity_id if anchor.entity_id in AREAS_BY_ID else find_area(anchor.label)


def _screen_args(built: Any) -> StageScreen:
    return new_screen(
        built.template,
        built.title,
        built.glasses_chip,
        built.crumb,
        built.anchors,
        built.payload,
        kind=getattr(built, "kind", None),
    )


def _hhmm_label(minutes: int) -> str:
    return f"{minutes}-minute"


def _day_anchors(day: ItineraryDay) -> list[VoiceAnchor]:
    return [
        VoiceAnchor(ref=s.anchor_ref, entity_type="slot", entity_id=s.slot_id, label=s.title)
        for s in day.slots
    ]


def resolve_slot(day: ItineraryDay, ref: str) -> ItinerarySlot | None:
    """A stop of ``day`` by ref ("#5"), name ("Kiyomizu"), or meal word ("lunch")."""
    anchors = _day_anchors(day)
    found = match_anchor(anchors, ref)
    word = ref.strip().casefold()
    if found is None and word in _MEALS:
        meals = [s for s in day.slots if s.kind == "meal"]
        return next((s for s in meals if word in s.title.casefold()), meals[0] if meals else None)
    if found is None:
        return None
    return next(s for s in day.slots if s.slot_id == found.entity_id)


def _renumber(slots: list[ItinerarySlot]) -> list[ItinerarySlot]:
    return [s.model_copy(update={"anchor_ref": f"#{i}"}) for i, s in enumerate(slots, start=1)]


def _slot_rows(day: ItineraryDay) -> list[dict[str, str]]:
    return [{"ref": s.anchor_ref, "start": s.start, "title": s.title} for s in day.slots]


def _day_number(target: str | None) -> int | None:
    if not target:
        return None
    digits = re.search(r"\d+", target)
    if digits is not None:
        return int(digits.group())
    return parse_ref(re.sub(r"\bday\b", "", target.casefold()).strip())


class StageTools:
    """The tool implementations for one user."""

    def __init__(
        self,
        sources: Callable[[UserId], Sources],
        leg_time: LegTime | None,
        today: Callable[[], date],
    ) -> None:
        self._sources = sources
        self._leg_time = leg_time
        self._today = today

    def schemas(self) -> list[dict[str, Any]]:
        return [spec.schema() for spec in SPECS]

    async def run(self, ops: StageOps, name: str, raw: dict[str, Any]) -> Result:
        """Run the tool ``name``; an unknown tool or bad arguments come back as an error."""
        spec = next((s for s in SPECS if s.name == name), None)
        if spec is None:
            return _error(f"unknown tool {name!r}; tools: {', '.join(s.name for s in SPECS)}")
        try:
            args = spec.args.model_validate(raw)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'arguments'}: {e['msg']}"
                for e in exc.errors()
            )
            return _error(f"invalid arguments for {name}: {problems}")
        handler: Callable[[StageOps, Any], Awaitable[Result]] = getattr(self, name)
        return await handler(ops, args)

    # --- research ----------------------------------------------------------------------

    async def show_areas(self, ops: StageOps, args: ShowAreasArgs) -> Result:
        if "kyoto" not in args.city.casefold():
            return _error("this demo only covers Kyoto")
        built = await areas_moodboard(self._sources(ops.user_id), args.city, args.wants)
        await ops.push(_screen_args(built))
        return {
            "shown": "moodboard",
            "areas": [{"ref": a.ref, "name": a.label} for a in built.anchors],
            "spoken": built.spoken,
        }

    async def _area(self, ops: StageOps, ref: str) -> tuple[str, str] | Result:
        """(ref, area id) for a spoken ref on the active screen, or an error result."""
        screen = await ops.active()
        anchor = await ops.resolve(ref, screen)
        if anchor is not None:
            area_id = _area_id(anchor)
            if area_id is None:
                return _error(f"{anchor.ref} {anchor.label} is not an area")
            return anchor.ref, area_id
        slug = find_area(ref)
        if slug is not None:
            number = [a.id for a in AREAS].index(slug) + 1
            return f"#{number}", slug
        valid = _valid_refs(screen.anchors) if screen is not None else "none"
        return _error(f"unknown ref {ref!r}; valid refs on screen: {valid}")

    async def compare_areas(self, ops: StageOps, args: CompareAreasArgs) -> Result:
        pairs: list[tuple[str, str]] = []
        for ref in args.refs:
            found = await self._area(ops, ref)
            if isinstance(found, dict):
                return found
            pairs.append(found)
        if len({area for _, area in pairs}) < 2:
            return _error("pick two different areas to compare")
        built = await compare_areas(self._sources(ops.user_id), pairs, args.criteria)
        await ops.push(_screen_args(built))
        payload = built.payload
        names = [c["title"] for c in payload["columns"]]
        return {
            "shown": "comparison",
            "areas": [{"ref": a.ref, "name": a.label} for a in built.anchors],
            "metrics": [
                {
                    "label": m["label"],
                    "values": dict(zip(names, m["values"], strict=True)),
                    "best": names[m["best_index"]] if m["best_index"] is not None else None,
                }
                for m in payload["metrics"]
            ],
            "spoken": built.spoken,
        }

    async def open_area(self, ops: StageOps, args: OpenAreaArgs) -> Result:
        if args.ref is None:
            anchor = await ops.selected()
            if anchor is None:
                return _error("nothing is selected; ask the user which area to open")
            found = await self._area(ops, anchor.ref)
        else:
            found = await self._area(ops, args.ref)
        if isinstance(found, dict):
            return found
        ref, area_id = found
        await ops.nav("drill_in", ref, f"→ {AREAS_BY_ID[area_id].name}")
        built = await area_reader(self._sources(ops.user_id), area_id, args.question)
        await ops.push(_screen_args(built))
        return {
            "shown": "reader",
            "area": built.title,
            "sections": [
                {"heading": s["heading"], "summary": s["summary"]}
                for s in built.payload["sections"]
            ],
            "can_pin": True,
            "spoken": built.spoken,
        }

    # --- planning ----------------------------------------------------------------------

    async def plan_trip(self, ops: StageOps, args: PlanTripArgs) -> Result:
        if args.basecamp:
            pinned = find_area(args.basecamp)
            if pinned is None:
                found = await self._area(ops, args.basecamp)
                if isinstance(found, dict):
                    return found
                pinned = found[1]
            await pin_area(ops, pinned)
        slug = find_area(ops.basecamp) if ops.basecamp else None
        if slug is None:
            return _error(
                "no basecamp is pinned yet; ask the user which area to pin as basecamp "
                "(open it and tap Pin)"
            )
        start: date | None = None
        if args.start_date:
            try:
                start = date.fromisoformat(args.start_date)
            except ValueError:
                return _error("start_date must be an ISO date like 2027-03-20")
        built = await trip_plan(
            self._sources(ops.user_id), slug, args.days, start, args.rain_backup
        )
        checked = await check_trip(
            ItineraryTimelinePayload.model_validate(built.payload), self._leg_time
        )
        screen = _screen_args(built).model_copy(update={"payload": checked.model_dump(mode="json")})
        await ops.push(screen)
        day_one = checked.days[0]
        return {
            "shown": "itinerary",
            "basecamp": AREAS_BY_ID[slug].name,
            "days": len(checked.days),
            "day_1": _slot_rows(day_one),
            "rain_swaps": sum(1 for s in day_one.slots if s.rain_swap),
            "issues": [{"kind": i.kind, "message": i.message} for i in checked.issues],
            "spoken": built.spoken,
        }

    async def edit_day(self, ops: StageOps, args: EditDayArgs) -> Result:
        screen = await ops.active()
        if screen is None or screen.template != "itinerary_timeline":
            return _error("there is no itinerary on screen; plan the trip first")
        if args.move is None and args.add is None and args.remove is None:
            return _error("nothing to change; give move, add or remove")
        itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
        key = f"day_{args.day}" if args.day is not None else itinerary.active_day
        day = next((d for d in itinerary.days if d.key == key), None)
        if day is None:
            return _error(f"there is no {key}; days: {', '.join(d.key for d in itinerary.days)}")

        work = day
        notes: list[str] = []

        def unknown(ref: str) -> Result:
            stops = ", ".join(f"{s.anchor_ref} {s.title}" for s in work.slots)
            return _error(f"no stop matches {ref!r} on {work.label}; stops: {stops}")

        if args.remove is not None:
            gone = resolve_slot(work, args.remove)
            if gone is None:
                return unknown(args.remove)
            kept = [s for s in work.slots if s.slot_id != gone.slot_id]
            work = work.model_copy(update={"slots": _renumber(kept)})
            notes.append(f"removed {gone.title}")
        if args.move is not None:
            move = args.move
            reference = move.before or move.after
            if reference is None and move.at is None:
                return _error("say a time to move it to, or what to move it before or after")
            if reference is not None and move.at is not None:
                return _error("give either a time (at) or a stop (before/after), not both")
            moving = resolve_slot(work, move.slot)
            if moving is None:
                return unknown(move.slot)
            if move.at is not None:
                if moving.kind in _JOURNEYS:
                    return _error(f"{moving.title} is a booked {moving.kind}; its time is fixed")
                work = retime_slot(work, moving.slot_id, move.at)
                notes.append(f"moved {moving.title} to {move.at}")
            elif reference is not None:
                anchor = resolve_slot(work, reference)
                if anchor is None:
                    return unknown(reference)
                if anchor.slot_id == moving.slot_id:
                    return _error("a stop can't be moved relative to itself")
                remaining = [s for s in work.slots if s.slot_id != moving.slot_id]
                index = next(i for i, s in enumerate(remaining) if s.slot_id == anchor.slot_id)
                index += 0 if move.before else 1
                work = move_slot(work, moving.slot_id, index)
                notes.append(
                    f"moved {moving.title} {'before' if move.before else 'after'} {anchor.title}"
                )
            if args.add is not None:
                work, _ = await check_day(work, self._leg_time)  # so the new stop lands in order
        if args.add is not None:
            add = args.add
            stop = ItinerarySlot(
                slot_id=f"{day.key}_add_{uuid4().hex[:6]}",
                anchor_ref="#0",
                start=add.start,
                duration_min=add.duration_min,
                title=add.title,
                kind=add.kind,
                fixed_start=True,
            )
            work = add_slot(work, stop)
            notes.append(f"added a {_hhmm_label(add.duration_min)} {add.title} at {add.start}")

        checked, issues = await check_day(work, self._leg_time)
        days = [checked if d.key == day.key else d for d in itinerary.days]
        kept_issues = [i for i in itinerary.issues if i.day_key != day.key]
        updated = itinerary.model_copy(update={"days": days, "issues": [*kept_issues, *issues]})
        patched = screen.model_copy(
            update={
                "payload": updated.model_dump(mode="json"),
                "anchors": _anchors_after(screen.anchors, day, checked),
            }
        )
        await ops.patch(patched, changed_refs([day], [checked]), undoable=True)

        titles = {s.slot_id: s.title for s in checked.slots}
        joined = " and ".join(notes)
        spoken = joined[:1].upper() + joined[1:] + "."  # keep the stops' own capitals
        if issues:
            first = issues[0]
            fix = (
                f"; tap the fix to start it at {first.suggested_start}"
                if first.suggested_start
                else ""
            )
            spoken += f" Heads up: {first.message}{fix}."
        return {
            "edited": checked.label,
            "changes": notes,
            "stops": _slot_rows(checked),
            "issues": [
                {
                    "stop": titles.get(i.slot_id, i.slot_id),
                    "kind": i.kind,
                    "message": i.message,
                    "suggested_start": i.suggested_start,
                }
                for i in issues
            ],
            "undo": "the Undo chip is showing",
            "spoken": spoken,
        }

    # --- navigation and saving ---------------------------------------------------------

    async def navigate(self, ops: StageOps, args: NavigateArgs) -> Result:
        screen = await ops.active()
        if args.action == "open_stack":
            await ops.nav("open_stack")
            return {"spoken": "Here are your recent screens."}
        if args.action == "switch_tab":
            number = _day_number(args.target)
            if screen is None or screen.template != "itinerary_timeline":
                return _error("there is no itinerary on screen")
            if number is None or not await switch_day(ops, screen, f"day_{number}"):
                return _error(f"there is no day {args.target!r} in this itinerary")
            return {"day": number, "spoken": f"Showing Day {number}."}
        recent = await ops.recent()
        exclude = screen.screen_id if screen is not None else None
        target = find_recent(recent, args.target or "", exclude)
        if target is None:
            crumbs = ", ".join(s.crumb for s in recent if s.screen_id != exclude) or "none"
            return {
                "error": f"no recent screen matches {args.target!r}; recent: {crumbs}",
                "spoken": "I don't have that screen in your recent ones.",
            }
        if await ops.recall(target.screen_id, from_screen_id=exclude) is None:
            return _error("that screen is no longer available")
        return {"recalled": target.crumb, "spoken": f"Back to {screen_name(target)}."}

    async def list_trips(self, ops: StageOps) -> Result:
        """ "Show my trips": the user's trips by name (no screen change)."""
        return await trip_tools.list_trips(self._sources(ops.user_id).trips, ops.user_id)

    async def open_trip_itinerary(self, ops: StageOps, args: OpenTripArgs) -> Result:
        return await trip_tools.open_trip(
            ops, self._sources(ops.user_id).trips, self._leg_time, self._today(), args.trip
        )

    async def save_draft(self, ops: StageOps, args: SaveDraftArgs) -> Result:
        title = await ops.save_title(normalise_title(args.title))
        if await ops.offer_save(title) is None:
            return {"error": "there is no itinerary on screen to save", "already_said": True}
        return {
            "title": title,
            "confirm_sheet": "open; nothing is saved until the user confirms",
            "spoken": f"I've opened the save sheet for {title}. Confirm to save it.",
        }


def _anchors_after(
    anchors: list[VoiceAnchor], before: ItineraryDay, after: ItineraryDay
) -> list[VoiceAnchor]:
    """The screen's slot anchors, rebuilt for the edited day when that day had them."""
    old_ids = {s.slot_id for s in before.slots}
    mine = [a for a in anchors if a.entity_type == "slot" and a.entity_id in old_ids]
    if not mine:
        return anchors
    others = [a for a in anchors if a not in mine]
    return [*others, *_day_anchors(after)]
