"""The Stage brain: one voice turn, from lock-on to the spoken reply.

A turn runs in this order, so the screen reacts before anything slow happens:

1. Lock-on (deterministic, no model): find the anchors the utterance points at, pulse them with a
   pill naming the intent, and play a cached filler line.
2. Fast paths (no model): undo, go back, show day N, recent screens, save as, and "lock it in"
   (pin the basecamp, then plan the days when the same breath asks for them).
3. The model, with tools (at most 4 tool rounds, 20 s overall).
4. If the model is missing, errors or times out before doing anything: the offline router, which
   covers the storyboard's six beats with keyword rules.

The brain changes the Stage only through ``StageOps`` and the tools in ``tools.py``.
"""

import asyncio
import json
import logging
from collections import deque
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import Runnable

from nexus.application.clock import utcnow
from nexus.domain.ledger import UserId
from nexus.unreleased.stage.actions import (
    area_of_anchor,
    describe_stops,
    meal_anchors,
    pin_area,
    screen_subject,
    undo_screen,
)
from nexus.unreleased.stage.builders import IdeasLike, PlacesLike, RoutesLike, Sources, find_area
from nexus.unreleased.stage.controller import Brain
from nexus.unreleased.stage.feasibility import LegTime
from nexus.unreleased.stage.fixtures import AREAS_BY_ID
from nexus.unreleased.stage.intent import (
    FILLERS,
    FastPath,
    Intent,
    PinIntent,
    lock_on,
    normalise_title,
    parse_fast,
    parse_pin,
    trim_spoken,
)
from nexus.unreleased.stage.legs import routes_leg_time
from nexus.unreleased.stage.ops import StageOps
from nexus.unreleased.stage.router import FallbackRouter, plan_args
from nexus.unreleased.stage.schemas import ItineraryTimelinePayload, StageScreen
from nexus.unreleased.stage.tools import (
    NavigateArgs,
    OpenTripArgs,
    Result,
    SaveDraftArgs,
    StageTools,
)
from nexus.unreleased.stage.trips_source import TripsLike

log = logging.getLogger(__name__)

MAX_TRIPS_LISTED = 12
TRIP_FAST = ("trips", "open_trip")
TOOL_ROUNDS = 4
TURN_BUDGET_S = 20.0
HISTORY_TURNS = 8

SYSTEM_PROMPT = """\
You are Prime, the assistant in the Nexus app, a calm trip co-planner on a voice-first stage. \
The user talks and taps; the screen on the stage changes through your tools. You can open the \
user's own trips and plan a new Kyoto trip from scratch.

Your reply is SPOKEN aloud: at most 2 short sentences and 45 words, no lists, no markdown, no \
emoji. Quote only figures that appear in tool results; never invent places, times, distances \
or numbers. Pass the user's spoken refs ("#2", "Okazaki", "lunch") to tools, never ids.

The user's own trips are listed in <trips>: open_trip_itinerary opens one by name or number \
and its stops and times are real, so never invent or add stops of your own; edit_day edits only \
the screen, and save_draft always makes a NEW trip, so say the original trip is never changed. \
If <trips> is none, say plainly that they have no trips yet.

How a new trip comes together: show_areas for the first request (then ask which two areas fit), \
compare_areas for two areas, open_area for one (it can be pinned as the basecamp), plan_trip \
once a basecamp is pinned, edit_day to move, add or remove stops, navigate to go back, switch \
day or show recent screens, save_draft to save the itinerary (the user confirms on screen). \
"Lock it in", "lock Okazaki in" or "pin it" means pin the basecamp, then plan: call plan_trip with \
basecamp set to that area (the one named, else the one on screen). Never tell the user to tap \
Pin, and never open a screen that is already active: check <active_stage> first. \
If a tool returns an error, fix the call or tell the user plainly what is missing. After a tool \
succeeds, say its result in one or two spoken sentences; the screen already shows the details.
"""


def _text(message: BaseMessage) -> str:
    content = message.content
    if isinstance(content, str):
        return content
    parts = [p if isinstance(p, str) else str(p.get("text", "")) for p in content]
    return "".join(parts)


class _Run:
    """What the tools did during one turn."""

    def __init__(self) -> None:
        self.calls = 0
        self.last_spoken = ""


class StageBrain:
    """The LLM turn for one user: lock-on, fast paths, the model with tools, the offline router.

    ``model=None`` runs the demo with no model at all. ``sources`` builds the user's data
    sources (live Places/Routes/Ideas, all optional). ``leg_time`` supplies live travel times to
    the feasibility check (``legs.routes_leg_time``); without it the check estimates from
    distance.
    """

    def __init__(
        self,
        model: BaseChatModel | None,
        sources: Callable[[UserId], Sources],
        leg_time: LegTime | None = None,
        *,
        clock: Callable[[], datetime] = utcnow,
        turn_budget_s: float = TURN_BUDGET_S,
    ) -> None:
        self._model = model
        self._clock = clock
        self._sources = sources
        self._budget = turn_budget_s
        self._tools = StageTools(sources, leg_time, self._today)
        self._router = FallbackRouter(self._tools, self._today)
        self._history: deque[tuple[str, str]] = deque(maxlen=HISTORY_TURNS)
        self._bound: Runnable[Any, Any] | None = None

    def _today(self) -> date:
        return self._clock().date()

    # --- the turn ----------------------------------------------------------------------

    async def turn(self, text: str, ops: StageOps, turn_id: str) -> None:
        text = text.strip()
        if not text:
            return
        screen = await ops.active()
        fast = parse_fast(text)
        if fast is not None and fast.kind in TRIP_FAST and self._sources(ops.user_id).trips is None:
            fast = None  # no trips behind this socket: leave it to the planner
        spoken = ""

        pin = parse_pin(text) if fast is None else None
        intent: Intent | None = None

        # 1. Lock-on, before any slow work.
        if pin is not None:
            await ops.target([], "Sketching Day 1…" if pin.plan else "Pinning basecamp…")
            if pin.plan:
                await ops.say(FILLERS["plan"])
        elif fast is None or fast.kind == "save":
            intent = lock_on(
                text,
                screen.template if screen is not None else None,
                screen.anchors if screen is not None else [],
                await ops.selected(),
                meal_anchors(screen),
            )
            if intent is not None:
                await ops.target(intent.refs, intent.pill, screen=screen)
                if intent.filler:
                    await ops.say(intent.filler)

        # 2. Fast paths, 3. the model, 4. the offline router.
        if intent is not None and intent.only_pointing:
            spoken = describe_stops(screen, intent.refs)  # "What's the second stop?": no model
        elif pin is not None:
            spoken = await self._pin(pin, text, ops, screen)
        elif fast is not None:
            spoken = await self._fast(fast, ops, screen)
        else:
            sure = await self._router.sure_edit(text, ops)
            spoken = sure if sure is not None else await self._think(text, ops)

        spoken = trim_spoken(spoken)
        if spoken:
            await ops.say(spoken)
        self._history.append((text, spoken or "Done."))

    # --- pinning -----------------------------------------------------------------------

    async def _pin(
        self, pin: PinIntent, text: str, ops: StageOps, screen: StageScreen | None
    ) -> str:
        """Pin the basecamp (no model), then plan the days if the same breath asked for them."""
        slug = pin.area
        if slug is None and screen is not None and screen.template == "deep_dive_reader":
            slug = find_area(screen_subject(screen))
        if slug is None:
            slug = area_of_anchor(await ops.selected())
        if slug is None:
            return "Which area should be your basecamp? Open one and say lock it in."
        await pin_area(ops, slug, screen)
        if not pin.plan:
            return f"{AREAS_BY_ID[slug].name} is your basecamp. Say sketch Day 1 when you're ready."
        args = plan_args(text, self._today(), rain_backup=pin.rain_backup)
        try:
            return await self._spoken(self._tools.plan_trip(ops, args))
        except Exception:
            log.exception("stage plan after pin failed")
            return "Sorry, something went wrong."

    # --- fast paths --------------------------------------------------------------------

    async def _fast(self, fast: FastPath, ops: StageOps, screen: StageScreen | None) -> str:
        if fast.kind == "undo":
            if screen is not None and await undo_screen(ops, screen):
                return "Undone."
            return "There's nothing to undo."
        if fast.kind == "back":
            return await self._spoken(
                self._tools.navigate(ops, NavigateArgs(action="recall", target=fast.arg))
            )
        if fast.kind == "show_day":
            return await self._spoken(
                self._tools.navigate(ops, NavigateArgs(action="switch_tab", target=fast.arg))
            )
        if fast.kind == "recent":
            return await self._spoken(self._tools.navigate(ops, NavigateArgs(action="open_stack")))
        if fast.kind == "trips":
            return await self._spoken(self._tools.list_trips(ops))
        if fast.kind == "open_trip":
            args = OpenTripArgs(trip=fast.arg or "next")
            return await self._spoken(self._tools.open_trip_itinerary(ops, args))
        title = normalise_title(fast.arg or "")
        return await self._spoken(self._tools.save_draft(ops, SaveDraftArgs(title=title)))

    @staticmethod
    async def _spoken(result: Any) -> str:
        found: Result = await result
        if found.get("already_said"):
            return ""
        spoken = found.get("spoken")
        if isinstance(spoken, str) and spoken:
            return spoken
        error = str(found.get("error", "")).split(";")[0].strip()
        return f"Sorry, {error}." if error else ""

    # --- the model ---------------------------------------------------------------------

    async def _think(self, text: str, ops: StageOps) -> str:
        run = _Run()
        if self._model is not None:
            try:
                async with asyncio.timeout(self._budget):
                    reply = await self._run_model(self._model, text, ops, run)
            except Exception:
                log.warning("stage model turn failed", exc_info=True)
                if run.calls:
                    return trim_spoken(run.last_spoken) or "Sorry, something went wrong."
            else:
                return trim_spoken(reply) or trim_spoken(run.last_spoken)
        try:
            return await self._router.run(text, ops)
        except Exception:
            log.exception("stage router failed")
            return "Sorry, something went wrong."

    async def _run_model(self, model: BaseChatModel, text: str, ops: StageOps, run: _Run) -> str:
        if self._bound is None:
            self._bound = model.bind_tools(self._tools.schemas())
        messages: list[BaseMessage] = [
            SystemMessage(
                content="\n".join(
                    part
                    for part in (
                        SYSTEM_PROMPT,
                        await self._stage_block(ops),
                        await self._trips_block(ops),
                    )
                    if part
                )
            ),
        ]
        for said, replied in self._history:
            messages += [HumanMessage(content=said), AIMessage(content=replied)]
        messages.append(HumanMessage(content=text))

        for _ in range(TOOL_ROUNDS):
            answer = await self._bound.ainvoke(messages)
            if not isinstance(answer, AIMessage) or not answer.tool_calls:
                return _text(answer)
            messages.append(answer)
            for index, call in enumerate(answer.tool_calls):
                result = await self._call(ops, call["name"], call["args"], run)
                messages.append(
                    ToolMessage(
                        content=json.dumps(result, ensure_ascii=False, default=str),
                        tool_call_id=call["id"] or f"call_{index}",
                        name=call["name"],
                    )
                )
        # Out of tool rounds: the model has to answer with what it has.
        return _text(await model.ainvoke(messages))

    async def _call(self, ops: StageOps, name: str, args: dict[str, Any], run: _Run) -> Result:
        try:
            result = await self._tools.run(ops, name, args)
        except Exception:
            log.exception("stage tool %s failed", name)
            return {"error": f"{name} failed; tell the user it didn't work"}
        run.calls += 1
        spoken = result.get("spoken")
        if isinstance(spoken, str) and "error" not in result:
            run.last_spoken = spoken
        return result

    async def _stage_block(self, ops: StageOps) -> str:
        screen = await ops.active()
        lines = ["<active_stage>", f"today: {self._today().isoformat()}"]
        if screen is None:
            lines.append("template: none")
        else:
            lines += [f"template: {screen.template}", f"title: {screen.title}"]
            if screen.template != "itinerary_timeline":
                lines.append("anchors: " + "; ".join(f"{a.ref} {a.label}" for a in screen.anchors))
            else:
                lines += self._itinerary_lines(screen)
        selected = await ops.selected()
        lines.append(f"selected: {selected.ref} {selected.label}" if selected else "selected: none")
        lines.append(f"basecamp: {ops.basecamp or 'none'}")
        crumbs = [
            s.crumb
            for s in await ops.recent(6)
            if screen is None or s.screen_id != screen.screen_id
        ]
        lines.append("recent: " + (", ".join(crumbs) or "none"))
        lines.append("</active_stage>")
        return "\n".join(lines)

    async def _trips_block(self, ops: StageOps) -> str:
        """The user's trips by number and name (never ids); empty when trips are not wired."""
        trips = self._sources(ops.user_id).trips
        if trips is None:
            return ""
        try:
            found = await trips.list_trips(ops.user_id)
        except Exception:
            log.warning("stage trips lookup failed", exc_info=True)
            return ""
        rows = [f"{t.ref} {t.destination} ({t.when()})" for t in found[:MAX_TRIPS_LISTED]]
        return "\n".join(["<trips>", "; ".join(rows) or "none", "</trips>"])

    @staticmethod
    def _itinerary_lines(screen: StageScreen) -> list[str]:
        itinerary = ItineraryTimelinePayload.model_validate(screen.payload)
        day = next((d for d in itinerary.days if d.key == itinerary.active_day), None)
        lines = [f"days: {', '.join(d.key for d in itinerary.days)}"]
        if itinerary.source_trip is not None:
            lines.append(f"source: the user's own {itinerary.city} trip (real stops)")
        if day is not None:
            lines.append(f"active_day: {day.key} ({day.label})")
            lines.append(
                "slots: " + "; ".join(f"{s.anchor_ref} {s.start} {s.title}" for s in day.slots)
            )
        issues = [i.message for i in itinerary.issues if day is not None and i.day_key == day.key]
        if issues:
            lines.append("issues: " + "; ".join(issues))
        return lines


def make_sources(
    places: PlacesLike | None = None,
    routes: RoutesLike | None = None,
    ideas: IdeasLike | None = None,
    trips: TripsLike | None = None,
) -> Callable[[UserId], Sources]:
    """Per-user data sources over the app's (optional) Places, Routes, IdeaFinder and trips."""

    def sources(user_id: UserId) -> Sources:
        return Sources(user_id=user_id, places=places, routes=routes, ideas=ideas, trips=trips)

    return sources


def make_brain_factory(
    model: BaseChatModel | None,
    sources: Callable[[UserId], Sources],
    routes: RoutesLike | None = None,
    *,
    clock: Callable[[], datetime] = utcnow,
) -> Callable[[UserId], Brain]:
    """A ``brain_factory`` for ``make_controller_factory``: one brain (and history) per user.

    The brain is kept per user, so a reconnecting socket carries on the conversation.
    ``routes`` (when set) gives the feasibility check live travel times.
    """
    brains: dict[UserId, Brain] = {}

    def factory(user_id: UserId) -> Brain:
        brain = brains.get(user_id)
        if brain is None:
            leg_time = routes_leg_time(routes, user_id) if routes is not None else None
            brain = StageBrain(model, sources, leg_time, clock=clock)
            brains[user_id] = brain
        return brain

    return factory
