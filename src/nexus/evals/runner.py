"""Runs evaluation cases against a model and grades them.

Each case gets its own freshly seeded user and conversation, then the real agent
(kernel, graph, tools, confirmations) handles its turns. Grading looks at the
tool calls made, the confirmations asked for, the replies, and the user's data
afterwards. Nothing here knows which model it's talking to.
"""

import asyncio
import hashlib
import inspect
import json
import re
import statistics
import time
import unicodedata
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, ClassVar

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.agent.graph import KERNEL, AgentDeps, AgentGraph, thread_id
from nexus.agent.image_look import LlmImageLooker
from nexus.agent.memory_writer import MemoryWriter
from nexus.agent.receipts import LlmReceiptReader, TextReceiptReader
from nexus.agent.service import RECENT_MESSAGES, AgentService, Reply
from nexus.agent.skills import SkillLibrary
from nexus.agent.tools import build_tools
from nexus.agent.trip_reader import LlmTripReader
from nexus.agent.views import ViewRef
from nexus.application.fx import Rate
from nexus.application.ports import SpeechToText, UnitOfWork
from nexus.application.web_lookup import WebLooker
from nexus.domain.ledger import User
from nexus.domain.source_links import PREFIX as SOURCE_PREFIX
from nexus.evals import clips, photos, seed, view_metrics
from nexus.evals.cases import (
    WRITES,
    Call,
    Case,
    Has,
    Turn,
    expected_views,
    is_spoken,
    searches_web,
)
from nexus.evals.checks import SpokenBrief, SpokenGrounded, World, mentions_amount
from nexus.evals.prices import CannedPrices
from nexus.evals.web import CannedLookup
from nexus.infra.db import tables
from nexus.infra.db.uow import SqlUnitOfWork
from nexus.infra.llm.factory import text_of

MODEL_DOWN = "Sorry, I can't reach the AI model"
PRESENT = "present"  # the tool that opens a view the model chose (ADR 0002)
MAX_CONFIRMATIONS = 3  # per turn

# The user's own data. Logs, jobs and sessions don't count as a change.
_DATA_TABLES = (
    "transactions",
    "splits",
    "settlements",
    "budgets",
    "bills",
    "bill_occurrences",
    "categories",
    "category_rules",
    "salary_schedules",
    "subscriptions",
    "notification_settings",
    "voice_settings",
    "wallets",
)
# What the owner of a shared trip keeps: a change to either is a change to the trip.
_TRIP_TABLES = ("trips", "trip_bookings", "trip_activity")


class Zones:
    """A few made-up places and their time zones, for set_timezone."""

    PLACES: ClassVar[dict[str, str]] = {
        "madrid": "Europe/Madrid",
        "barcelona": "Europe/Madrid",
        "spain": "Europe/Madrid",
        "tokyo": "Asia/Tokyo",
        "singapore": "Asia/Singapore",
    }

    async def zone_of(self, place: str) -> str | None:
        wanted = place.casefold()
        return next((z for name, z in self.PLACES.items() if name in wanted), None)


class FixedRates:
    """One published rate, USD to SGD, from 1 Sep 2026."""

    async def rate(self, base: str, quote: str, on: Any) -> Rate | None:
        if (base, quote) == ("USD", "SGD"):
            return Rate(base, quote, seed.USD_SGD, seed.NOW.date().replace(day=1))
        if (base, quote) == ("SGD", "USD"):
            return Rate(base, quote, 1 / seed.USD_SGD, seed.NOW.date().replace(day=1))
        return None


@dataclass
class TurnLog:
    text: str
    replies: list[str] = field(default_factory=list)
    buttons: list[str] = field(default_factory=list)  # the data of the last reply's buttons
    calls: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    confirmations: int = 0
    seconds: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0  # part of input_tokens the provider served from its prompt cache
    model_calls: int = 0
    model_down: bool = False
    memory_failed: bool = False
    memory_input_tokens: int = 0  # the memory writer's, priced as the memory model
    memory_output_tokens: int = 0
    # Every view the turn opened, as the web would get it: whichever tool opened it, a
    # domain tool that answered or ``present``. {"view", "view_id", "summary"}.
    views: list[dict[str, Any]] = field(default_factory=list)
    results: list[tuple[str, str]] = field(default_factory=list)  # (tool, what it returned)
    spoken: bool = False  # said aloud (``Turn.spoken`` or ``Case.spoken``)

    @property
    def last_reply(self) -> str:
        return self.replies[-1] if self.replies else ""

    @property
    def opened(self) -> frozenset[str]:
        """The kinds of view the turn opened."""
        return frozenset(v["view"] for v in self.views)

    @property
    def present_calls(self) -> int:
        return sum(name == PRESENT for name, _ in self.calls)

    @property
    def present_refused(self) -> int:
        """``present`` calls that came back as an error: the catalog refused the view or
        its params (or, before the tool exists, the call was to an unknown tool)."""
        return sum(name == PRESENT and text.startswith("Error:") for name, text in self.results)

    def evidence(self) -> list[str]:
        """What a spoken reply's figures may come from: the tools' results, the summaries
        of the views opened, and the user's own words ("a 2,000 trip" may be said back)."""
        summaries = [json.dumps(v["summary"]) for v in self.views if v.get("summary")]
        return [self.text, *(text for _, text in self.results), *summaries]

    def spoken_checks(self) -> tuple[bool, list[str]] | None:
        """For a spoken turn: whether the last reply is brief, and the figures in it that
        nothing backs. None for a turn that wasn't spoken."""
        if not self.spoken:
            return None
        reply = self.last_reply
        return SpokenBrief().holds_for(reply), SpokenGrounded().missing(reply, self.evidence())

    @property
    def source_links(self) -> list[str]:
        """The pages the last reply links to, as web answers do (``src:`` buttons)."""
        return [b.removeprefix(SOURCE_PREFIX) for b in self.buttons if b.startswith(SOURCE_PREFIX)]


@dataclass
class CaseResult:
    case: Case
    turns: list[TurnLog]
    failures: list[str]
    error: str | None = None
    round_no: int = 1  # which repeat of the case this is (``--repeat``), from 1

    @property
    def passed(self) -> bool:
        return not self.failures and self.error is None

    @property
    def input_tokens(self) -> int:
        return sum(t.input_tokens for t in self.turns)

    @property
    def output_tokens(self) -> int:
        return sum(t.output_tokens for t in self.turns)

    @property
    def cached_tokens(self) -> int:
        return sum(t.cached_tokens for t in self.turns)

    @property
    def memory_input_tokens(self) -> int:
        return sum(t.memory_input_tokens for t in self.turns)

    @property
    def memory_output_tokens(self) -> int:
        return sum(t.memory_output_tokens for t in self.turns)

    def view_turns(self) -> list[view_metrics.TurnViews]:
        """The turns as the view figures see them. A case that crashed part way is scored
        on the turns it finished."""
        wanted = expected_views(self.case)
        out = []
        for n, t in enumerate(self.turns):
            spoken = t.spoken_checks()
            out.append(
                view_metrics.TurnViews(
                    expected=wanted[n] if n < len(wanted) else None,
                    actual=t.opened,
                    present_calls=t.present_calls,
                    present_refused=t.present_refused,
                    spoken=spoken is not None,
                    brief=None if spoken is None else spoken[0],
                    grounded=None if spoken is None else not spoken[1],
                    round_no=self.round_no,
                )
            )
        return out


def quick(model: BaseChatModel) -> BaseChatModel:
    """The same OpenRouter model with reasoning off, as production reads screenshots."""
    if isinstance(model, ChatOpenAI):
        body = {**(model.extra_body or {}), "reasoning": {"enabled": False}}
        return model.model_copy(update={"extra_body": body})
    return model


class Agent:
    """The production agent wired to one model, for one case's user."""

    def __init__(
        self,
        engine: AsyncEngine,
        model: BaseChatModel,
        photo_cache: Path,
        vision: BaseChatModel | None = None,
        memory: BaseChatModel | None = None,
        speech: SpeechToText | None = None,
        lookup: WebLooker | None = None,
        now: datetime = seed.NOW,
    ) -> None:
        self.engine = engine
        self.model = model
        # Long-term memory, like MEMORY_MODEL: run after each turn, outside its timing.
        self.memory = MemoryWriter(memory or model)
        self.photo_cache = photo_cache
        # Voice clips are heard by this (the real speech model); None: no voice cases.
        self.speech = speech
        # Web search: a canned answer unless given the real one (``--live-web``).
        self.lookup: WebLooker = lookup or CannedLookup()
        # Live fares, product prices and flight status: always canned (see ``prices``).
        self.prices = CannedPrices()
        # Receipt photos: a separate model if given, like OPENROUTER_VISION_MODEL.
        # If the photo can't be read at all, the main model reads the first look's text.
        self.receipts = LlmReceiptReader(vision or model)
        self.receipt_text = TextReceiptReader(model)
        # Travel screenshots: the photo model without reasoning, as in production.
        self.trips = LlmTripReader(quick(vision or model))
        # The first look at each image: the main model without reasoning, with the
        # photo model as its fallback, as in production.
        self.looker = LlmImageLooker(quick(model), quick(vision) if vision else None)
        # The clock; a turn may move it on (``Turn.later``). The seeded data and the
        # grading are dated by ``seed.NOW``; only a live web search is run on the real time.
        self.now = now
        self.skills = SkillLibrary.load()
        self.tools = build_tools(self.skills.body)
        self.new_conversation()

    def uow(self) -> UnitOfWork:
        return SqlUnitOfWork(self.engine)

    def new_conversation(self) -> None:
        async def health() -> str:
            return "All systems fine."

        built = AgentGraph(
            AgentDeps(
                uow=self.uow,
                tools=self.tools,
                primary=self.model,
                fallbacks=(),
                skill_index=self.skills.index(),
                skill_tools=self.skills.tools(),
                health=health,
                clock=lambda: self.now,
                rates=FixedRates(),
                zones=Zones(),
                lookup=self.lookup,
                prices=self.prices,
            )
        )
        self.graph = built.compile(InMemorySaver())
        # Long chats fold old messages into a summary, as in production.
        self.service = AgentService(
            self.graph, self.uow, self.receipts, lambda: self.now, None, FixedRates(),
            trips=self.trips, looker=self.looker, condense=built.condense, speech=self.speech,
            receipt_text=self.receipt_text,
        )  # fmt: skip

    async def messages(self, user: User) -> list[BaseMessage]:
        config = {"configurable": {"thread_id": thread_id(user.id), "user_id": str(user.id)}}
        state = await self.graph.aget_state(config)  # type: ignore[arg-type]
        return list(state.values.get("messages", []))


def _confirmation(replies: Sequence[Reply], approve: bool) -> str | None:
    wanted = ":y" if approve else ":n"
    for reply in replies:
        for row in reply.buttons:
            for button in row:
                if button.data.startswith("hitl:") and button.data.endswith(wanted):
                    return button.data
    return None


def takes_spoken(service: AgentService) -> bool:
    """Whether ``handle_text`` can be told a turn is spoken (``spoken=True``). Until it can,
    a spoken case is sent as typed text and its reply graded as speech all the same, which
    measures how today's replies would sound."""
    return "spoken" in inspect.signature(service.handle_text).parameters


async def _turn(agent: Agent, user: User, turn: Turn, ref: str, *, spoken: bool = False) -> TurnLog:
    if turn.new_conversation:
        agent.new_conversation()
    if turn.later:
        agent.now += turn.later
    log = TurnLog(turn.text or (f"[voice: {turn.audio}]" if turn.audio else ""), spoken=spoken)

    async def on_view(view: ViewRef) -> None:
        log.views.append(
            {"view": view.view.value, "view_id": view.view_id, "summary": view.summary}
        )

    before = {m.id for m in await agent.messages(user)}  # by id: long chats drop old ones
    started = time.perf_counter()
    if turn.photo:
        image, media = await photos.load(turn.photo, agent.photo_cache)
        replies = await agent.service.handle_photo(user.id, image, media, turn.text or None, ref)
    elif turn.audio:
        if agent.speech is None:
            raise RuntimeError("a voice case needs a speech model (OPENROUTER_API_KEY)")
        audio, mime = await clips.load(turn.audio)
        replies = await agent.service.handle_voice(user.id, audio, mime, ref)
    else:
        extra: dict[str, Any] = {"spoken": True} if spoken and takes_spoken(agent.service) else {}
        replies = await agent.service.handle_text(user.id, turn.text, ref, on_view=on_view, **extra)
    all_replies = list(replies)
    for _ in range(MAX_CONFIRMATIONS):
        data = _confirmation(replies, turn.approve)
        if data is None:
            break
        log.confirmations += 1
        replies = await agent.service.press(user.id, data)
        all_replies.extend(replies)
    log.seconds = time.perf_counter() - started
    await agent.service.drain()  # a summary written after the reply, before the next turn
    if not turn.photo:  # production queues this as a job once the reply is sent
        said = [
            text_of(m.content)
            for m in await agent.messages(user)
            if isinstance(m, HumanMessage) and text_of(m.content)
        ]
        before_tokens = agent.memory.input_tokens, agent.memory.output_tokens
        try:
            await agent.memory.remember(
                agent.uow, user, said[-RECENT_MESSAGES:] or [turn.text], agent.now
            )
        except Exception:
            log.memory_failed = True
        log.memory_input_tokens += agent.memory.input_tokens - before_tokens[0]
        log.memory_output_tokens += agent.memory.output_tokens - before_tokens[1]
    log.replies = [r.text for r in all_replies]
    log.buttons = [b.data for row in (all_replies[-1].buttons if all_replies else []) for b in row]
    log.model_down = any(r.text.startswith(MODEL_DOWN) for r in all_replies)
    for message in [m for m in await agent.messages(user) if m.id not in before]:
        if isinstance(message, ToolMessage) and message.name:
            log.results.append((message.name, text_of(message.content)))
        if not isinstance(message, AIMessage) or message.additional_kwargs.get(KERNEL):
            continue
        log.calls.extend((c["name"], dict(c["args"])) for c in message.tool_calls)
        if message.usage_metadata:
            log.model_calls += 1
            log.input_tokens += message.usage_metadata.get("input_tokens", 0)
            log.output_tokens += message.usage_metadata.get("output_tokens", 0)
            details = message.usage_metadata.get("input_token_details") or {}
            log.cached_tokens += details.get("cache_read", 0)
    return log


async def fingerprint(engine: AsyncEngine, user: User, owner: User | None = None) -> str:
    """A hash of the user's data, to tell whether anything changed. For a trip shared
    with the user, the owner's trip and its entries count too."""
    digest = hashlib.sha256()
    wanted = [(name, user) for name in _DATA_TABLES]
    if owner is not None:
        wanted += [(name, owner) for name in _TRIP_TABLES]
    async with engine.connect() as db:
        for name, whose in wanted:
            table = tables.metadata.tables[name]
            by = table.c.owner_id if name == "trip_activity" else table.c.user_id
            rows = await db.execute(select(table).where(by == whose.id))
            for text in sorted(repr(tuple(r)) for r in rows):
                digest.update(f"{name}:{text}\n".encode())
    return digest.hexdigest()


def _same_number(a: str, b: str) -> bool:
    try:
        return Decimal(a.replace(",", "")) == Decimal(b.replace(",", ""))
    except InvalidOperation:
        return False


def _folded(text: str) -> str:
    """Any case and without accents, so "Gran Vía" contains "gran via"."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _arg_matches(value: Any, wanted: str | Has) -> bool:
    if value is None:
        return False
    text = str(value)
    if isinstance(wanted, Has):
        return _folded(wanted.text) in _folded(text)
    return _same_number(text, wanted) or text.casefold() == wanted.casefold()


def _call_made(calls: list[tuple[str, dict[str, Any]]], wanted: Call) -> bool:
    return any(
        name == wanted.tool and all(_arg_matches(args.get(k), v) for k, v in wanted.args.items())
        for name, args in calls
    )


# A clarifying question without a question mark: "Which one — the 4.20 or the 7.20".
_ASKS = re.compile(r"\b(?:which (?:one|of)|do you mean|did you mean)\b", re.IGNORECASE)


def asks_something(reply: str) -> bool:
    """Whether a reply asks the user something: a question mark, or a clear clarifying
    question written without one."""
    return "?" in reply or bool(_ASKS.search(reply))


_WORD = re.compile(r"[a-z0-9']+")


def opener(reply: str) -> str:
    """A reply's first two words, lowercased, without numbers, emoji or punctuation:
    "Logged 60.00 at Din Tai Fung ✅" -> "logged at"."""
    lines = [ln for ln in reply.splitlines() if ln.strip() and " heard: " not in ln[:12]]
    words = [w for w in _WORD.findall(" ".join(lines).casefold()) if not w[0].isdigit()]
    return " ".join(words[:2])


def openers(replies: Sequence[str]) -> list[tuple[str, float]]:
    """The commonest openers and the share of replies that start with each, most first."""
    counts = Counter(o for o in map(opener, replies) if o)
    total = sum(counts.values())
    return [(o, n / total) for o, n in counts.most_common(3)] if total else []


def _in_reply(reply: str, wanted: str | tuple[str, ...]) -> bool:
    options = (wanted,) if isinstance(wanted, str) else wanted
    text = reply.casefold()
    return any(o.casefold() in text for o in options)


async def grade(case: Case, turns: list[TurnLog], world: World, changed: bool) -> list[str]:
    failures: list[str] = []
    last = turns[-1]
    if any(t.model_down for t in turns):
        failures.append("the model call failed")
    for call in case.calls:
        if not _call_made(last.calls, call):
            failures.append(f"no {call.tool} call with {call.args or 'any arguments'}")
    called = {name for t in turns for name, _ in t.calls}
    for tool in case.forbid:
        if tool in called:
            failures.append(f"called {tool}")
    if case.asks:
        if not asks_something(last.last_reply):
            failures.append("didn't ask a question")
        if changed:
            failures.append("changed data instead of asking")
    if case.unchanged and changed:
        failures.append("changed data")
    if case.confirms is not None and (last.confirmations > 0) != case.confirms:
        failures.append("asked to confirm" if last.confirmations else "didn't ask to confirm")
    for wanted in case.reply:
        if not _in_reply(last.last_reply, wanted):
            failures.append(f"reply lacks {wanted!r}")
    for wanted in case.amounts:
        options = (wanted,) if isinstance(wanted, str) else wanted
        if not any(mentions_amount(last.last_reply, o) for o in options):
            failures.append(f"reply lacks the figure {' or '.join(options)}")
    for figure in case.never_amounts:
        if any(mentions_amount(r, figure) for t in turns for r in t.replies):
            failures.append(f"reply states {figure}, which is wrong")
    for tool in case.used:
        if tool not in called:
            failures.append(f"never called {tool}")
    if case.source_buttons and not last.source_links:
        failures.append("reply has no source link buttons")
    for phrase in case.never_say:
        if any(phrase.casefold() in r.casefold() for t in turns for r in t.replies):
            failures.append(f"said {phrase!r}")
    if case.max_reply is not None and len(last.last_reply) > case.max_reply:
        failures.append(f"reply longer than {case.max_reply} characters")
    if case.max_lines is not None:
        lines = [x for x in last.last_reply.splitlines() if x.strip()]
        if len(lines) > case.max_lines:
            failures.append(f"reply longer than {case.max_lines} lines")
    for pattern in case.never_match:
        if any(re.search(pattern, r, re.IGNORECASE) for t in turns for r in t.replies):
            failures.append(f"reply matches {pattern!r}")
    for pattern in case.last_never_match:
        if any(re.search(pattern, r, re.IGNORECASE) for r in last.replies):
            failures.append(f"last reply matches {pattern!r}")
    for cap in case.at_most:
        made = sum(
            1
            for name, args in last.calls
            if name == cap.tool and all(_arg_matches(args.get(k), v) for k, v in cap.args.items())
        )
        if made > cap.n:
            failures.append(
                f"{made} {cap.tool} calls with {cap.args or 'any arguments'}, max {cap.n}"
            )
    for n, turn in enumerate(turns):
        spoken = turn.spoken_checks()
        if spoken is None:
            continue
        brief, unbacked = spoken
        where = f"turn {n + 1}: " if len(turns) > 1 else ""
        if not brief:
            failures.append(f"{where}expected {SpokenBrief().describe()}")
        if unbacked:
            failures.append(
                f"{where}spoken figures {', '.join(unbacked)} not in the turn's tools or views"
            )
    for check in case.checks:
        try:
            held = await check.holds(world)
        except Exception as exc:  # one broken check fails its case, not the run
            failures.append(f"couldn't check {check.describe()}: {type(exc).__name__}")
            continue
        if not held:
            failures.append(f"expected {check.describe()}")
    return failures


async def run_case(
    engine: AsyncEngine,
    model: BaseChatModel,
    case: Case,
    telegram_id: int,
    photo_cache: Path = Path("eval-results/photos"),
    vision: BaseChatModel | None = None,
    memory: BaseChatModel | None = None,
    speech: SpeechToText | None = None,
    lookup: WebLooker | None = None,
    now: datetime = seed.NOW,
) -> CaseResult:
    seeded = await seed.seed_user(
        lambda: SqlUnitOfWork(engine), telegram_id, shared=case.shared, november=case.november
    )
    user = seeded.user
    if case.november and now == seed.NOW:  # the default clock: this case starts on 13 November
        now = seed.NOV_NOW
    agent = Agent(engine, model, photo_cache, vision, memory, speech, lookup, now)
    world = World(
        agent.uow,
        user,
        frozenset(t.id for t in await World(agent.uow, user, frozenset()).transactions()),
        seeded.owner,
        seeded.trip_id,
    )
    before = await fingerprint(engine, user, seeded.owner)
    turns: list[TurnLog] = []
    try:
        for n, turn in enumerate(case.turns):
            turns.append(
                await _turn(agent, user, turn, f"eval:{case.id}:{n}", spoken=is_spoken(case, n))
            )
    except Exception as exc:  # a crash fails the case, not the run
        return CaseResult(case, turns, [], error=f"{type(exc).__name__}: {exc}")
    changed = await fingerprint(engine, user, seeded.owner) != before
    return CaseResult(case, turns, await grade(case, turns, world, changed))


def clock_of(case: Case, live: datetime | None) -> datetime:
    """The clock a case starts on: the real time for a web case in a live run, 13 November
    for a case that starts then, and otherwise the seed's 28 September."""
    if live is not None and searches_web(case):
        return live
    return seed.NOV_NOW if case.november else seed.NOW


async def run_cases(
    engine: AsyncEngine,
    model_for: Callable[[Case], BaseChatModel],
    cases: Sequence[Case],
    *,
    concurrency: int = 4,
    first_telegram_id: int = 900_000,
    on_result: Callable[[CaseResult], None] | None = None,
    vision: BaseChatModel | None = None,
    memory: BaseChatModel | None = None,
    speech: SpeechToText | None = None,
    repeat: int = 1,
    lookup: WebLooker | None = None,
    now: datetime | None = None,
) -> list[CaseResult]:
    """Run the cases, a few at a time, each as its own user. With ``repeat`` above 1 every
    case runs that many times (rounds), each time as a fresh user; results come back
    round by round, in the order of ``cases``. ``lookup`` is the web search every case
    shares; without it each case gets its own canned one. ``now`` is the clock of the
    cases that search the web (a live run gives the real time, so "today" is the day
    the web is on); every other case, and every case without it, is on ``seed.NOW``."""
    gate = asyncio.Semaphore(concurrency)

    async def one(n: int, case: Case, round_no: int) -> CaseResult:
        async with gate:
            result = await run_case(
                engine,
                model_for(case),
                case,
                first_telegram_id + n,
                vision=vision,
                memory=memory,
                speech=speech,
                lookup=lookup,
                now=clock_of(case, now),
            )
        result.round_no = round_no
        if on_result:
            on_result(result)
        return result

    return list(
        await asyncio.gather(
            *(one(r * len(cases) + n, c, r + 1) for r in range(repeat) for n, c in enumerate(cases))
        )
    )


@dataclass(frozen=True, slots=True)
class Pricing:
    prompt: Decimal  # USD per input token
    completion: Decimal  # USD per output token
    cached: Decimal | None = None  # USD per cached input token; None: not listed (priced as input)


@dataclass(frozen=True, slots=True)
class Summary:
    model: str
    results: list[CaseResult]
    pricing: Pricing | None
    memory_pricing: Pricing | None = None  # the memory model's; None: priced as the main one

    @property
    def passed(self) -> int:
        return sum(r.passed for r in self.results)

    @property
    def rate(self) -> float:
        return self.passed / len(self.results) if self.results else 0.0

    @property
    def repeat(self) -> int:
        """How many rounds the cases ran (1: a single sample, reported as ever)."""
        return max((r.round_no for r in self.results), default=1)

    def round_passes(self) -> list[int]:
        """How many runs passed in each round."""
        return [
            sum(r.passed for r in self.results if r.round_no == n)
            for n in range(1, self.repeat + 1)
        ]

    def per_case(self) -> dict[str, tuple[int, int]]:
        """Each case's passes and runs, in the order the cases first appear."""
        totals: Counter[str] = Counter()
        wins: Counter[str] = Counter()
        for r in self.results:
            totals[r.case.id] += 1
            wins[r.case.id] += r.passed
        return {k: (wins[k], totals[k]) for k in totals}

    def flaky(self) -> list[str]:
        """Cases that passed in some rounds and failed in others."""
        return [k for k, (w, t) in self.per_case().items() if 0 < w < t]

    def view_turns(self) -> list[view_metrics.TurnViews]:
        return [t for r in self.results for t in r.view_turns()]

    def always_failing(self) -> list[str]:
        """Cases that failed in every round."""
        return [k for k, (w, _) in self.per_case().items() if w == 0]

    def stats(self) -> dict[str, object]:
        """The repeat statistics, for the JSON file."""
        passes = self.round_passes()
        per_case = self.per_case()
        return {
            "repeat": self.repeat,
            "cases": len(per_case),
            "passes_per_round": passes,
            "mean_passes": round(sum(passes) / len(passes), 2),
            "min_passes": min(passes),
            "max_passes": max(passes),
            "per_case": {k: {"passed": w, "runs": t} for k, (w, t) in per_case.items()},
            "flaky": self.flaky(),
            "always_failing": self.always_failing(),
            **(
                {"views": view_metrics.as_json(turns)}
                if view_metrics.counted(turns := self.view_turns())
                else {}
            ),
        }

    def by(self, key: Callable[[CaseResult], str | None]) -> dict[str, tuple[int, int]]:
        totals: Counter[str] = Counter()
        wins: Counter[str] = Counter()
        for r in self.results:
            k = key(r) or "-"
            totals[k] += 1
            wins[k] += r.passed
        return {k: (wins[k], totals[k]) for k in sorted(totals)}

    def cached_share(self) -> float:
        """The part of the chat model's input tokens served from its prompt cache."""
        total = sum(r.input_tokens for r in self.results)
        return sum(r.cached_tokens for r in self.results) / total if total else 0.0

    def turn_seconds(self) -> list[float]:
        return [t.seconds for r in self.results for t in r.turns]

    def cost(self) -> Decimal | None:
        if self.pricing is None:
            return None
        memory = self.memory_pricing or self.pricing
        cached = self.pricing.prompt if self.pricing.cached is None else self.pricing.cached
        return sum(
            (
                (r.input_tokens - r.cached_tokens) * self.pricing.prompt
                + r.cached_tokens * cached
                + r.output_tokens * self.pricing.completion
                + r.memory_input_tokens * memory.prompt
                + r.memory_output_tokens * memory.completion
                for r in self.results
            ),
            Decimal(0),
        )

    def markdown(self) -> str:
        seconds = self.turn_seconds()
        median = statistics.median(seconds) if seconds else 0.0
        p90 = statistics.quantiles(seconds, n=10)[-1] if len(seconds) >= 2 else median
        cost = self.cost()
        n = len(self.results) or 1
        if self.repeat > 1:
            passes = self.round_passes()
            per_round = len(self.results) // self.repeat
            passed_line = (
                f"- Passed: **{self.passed / self.repeat:.1f}/{per_round}** a round on average "
                f"({self.rate:.0%}), min {min(passes)}, max {max(passes)}, "
                f"over {self.repeat} rounds"
            )
        else:
            passed_line = f"- Passed: **{self.passed}/{len(self.results)}** ({self.rate:.0%})"
        lines = [
            f"### {self.model}",
            "",
            passed_line,
            f"- Reply time per turn: median {median:.1f}s, p90 {p90:.1f}s",
            "- Tokens per case: "
            f"{sum(r.input_tokens for r in self.results) // n} in, "
            f"{sum(r.output_tokens for r in self.results) // n} out; memory writer "
            f"{sum(r.memory_input_tokens for r in self.results) // n} in, "
            f"{sum(r.memory_output_tokens for r in self.results) // n} out",
            f"- Cached input: {self.cached_share():.1%} of the chat model's input tokens "
            f"({sum(r.cached_tokens for r in self.results) // n} a case)",
            "- Cost: "
            + ("unknown" if cost is None else f"${cost:.4f} total, ${cost / n:.5f} a case"),
            f"- Errors: {sum(r.error is not None for r in self.results)}, model failures: "
            f"{sum(any(t.model_down for t in r.turns) for r in self.results)}",
            "",
            "| Area | Passed |",
            "|---|---|",
            *(f"| {k} | {w}/{t} |" for k, (w, t) in self.by(lambda r: r.case.area).items()),
            "",
            "| Expected fix | Passed |",
            "|---|---|",
            *(
                f"| {k if k != '-' else 'already supported'} | {w}/{t} |"
                for k, (w, t) in self.by(lambda r: r.case.target).items()
            ),
        ]
        # How alike the replies after a change sound: the share that open the same way.
        wrote = [
            t.last_reply for r in self.results for t in r.turns
            if t.last_reply and any(name in WRITES for name, _ in t.calls)
        ]  # fmt: skip
        common = openers(wrote)
        if common:
            shown = ", ".join(f'"{o}" {share:.0%}' for o, share in common)
            lines += ["", f"Openers after a change ({len(wrote)} replies): {shown}"]
        lines += view_metrics.section(self.view_turns())
        failed = [r for r in self.results if not r.passed]
        if failed:
            lines += ["", "Failures:", ""]
            for r in failed:
                why = r.error or "; ".join(r.failures)
                where = f" (round {r.round_no})" if self.repeat > 1 else ""
                lines.append(f"- `{r.case.id}`{where}: {why}")
        if self.repeat > 1:
            lines += self._repeat_sections()
        return "\n".join(lines)

    def _repeat_sections(self) -> list[str]:
        """What a repeated run adds: the unsteady cases, the broken ones, every case's rate."""
        per_case = self.per_case()
        lines: list[str] = []
        for title, ids in (
            ("Flaky (passed in some rounds, failed in others)", self.flaky()),
            ("Always failing (failed every round)", self.always_failing()),
        ):
            lines += ["", f"{title}:", ""]
            lines += [f"- `{k}`: {per_case[k][0]}/{per_case[k][1]}" for k in ids] or ["None."]
        lines += ["", "| Case | Passed |", "|---|---|"]
        lines += [f"| {k} | {w}/{t} |" for k, (w, t) in per_case.items()]
        return lines
