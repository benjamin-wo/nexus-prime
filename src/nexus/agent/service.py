"""What channels call. Turns graph runs into replies with buttons."""

import asyncio
import functools
import logging
import time as clock
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal, cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command

from nexus.agent import kernel, meal_photo, progress
from nexus.agent.card_privacy import _hidden, _hidden_caption, _hidden_look
from nexus.agent.graph import (
    BUTTONS,
    IMAGE,
    MEAL,
    MENU_ADDED,
    OWN_UNDO,
    RECEIPT,
    REF,
    SENT_AT,
    WROTE,
    strip_ids,
    thread_id,
)
from nexus.agent.holdings_reader import HoldingsReader, ScreenshotHoldings
from nexus.agent.image_look import (
    MAX_TEXT,
    PORTFOLIO_WORDS,
    TRAVEL_WORDS,
    ImageKind,
    ImageLook,
    ImageLooker,
    Route,
    meal_caption,
    route,
)
from nexus.agent.links import app_link
from nexus.agent.meal_reader import MealReader
from nexus.agent.ops_timing import SLOW_TURN_SECONDS, TurnTimer, record_turn
from nexus.agent.progress import StepSink, ViewSink
from nexus.agent.receipts import ReceiptDraft, ReceiptReader, ReceiptTextReader, caption_date
from nexus.agent.tools import HEALTH_OFF, UowFactory
from nexus.agent.trip_reader import TripReader, drafts
from nexus.agent.views import ViewRef
from nexus.application import bills as bill_cases
from nexus.application import bookings as booking_cases
from nexus.application import category_rules as rule_cases
from nexus.application import coach as coach_cases
from nexus.application import costs, food_entry, found_cards, health_menu
from nexus.application import departments as department_cases
from nexus.application import email as email_cases
from nexus.application import gym as gym_cases
from nexus.application import health as health_cases
from nexus.application import health_consent as health_consent_cases
from nexus.application import investments as investment_cases
from nexus.application import nutrition as nutrition_cases
from nexus.application import plans as plan_cases
from nexus.application import receipts as receipt_cases
from nexus.application import salary as salary_cases
from nexus.application import speech as speech_rules
from nexus.application import splits as split_cases
from nexus.application import subscriptions as subscription_cases
from nexus.application import transactions as tx_cases
from nexus.application import travel_research as research_cases
from nexus.application import trip_access as access_cases
from nexus.application import undo as undo_cases
from nexus.application import user_foods as user_foods_cases
from nexus.application import voice as voice_cases
from nexus.application.acting import as_actor
from nexus.application.categories import list_categories
from nexus.application.demo import DemoGate, Use
from nexus.application.fx import RateSource
from nexus.application.limits import RateLimited, RateLimiter
from nexus.application.people import known_people
from nexus.application.ports import ReceiptStore, SpeechError, SpeechToText
from nexus.application.users import get_user
from nexus.domain.chat import CHAT_KEEP, ChatLine, Speaker, channel_of, clip
from nexus.domain.coach import workout_title
from nexus.domain.departments import RunStatus
from nexus.domain.errors import Conflict, DuplicateSource, InvalidInput, NexusError, NotFound
from nexus.domain.investments import Position, clean_quantity, clean_symbol
from nexus.domain.ledger import Direction, MenuSection, Transaction, UserId
from nexus.domain.money import Money
from nexus.domain.phrases import Phrase, phrase
from nexus.domain.places import quoted
from nexus.domain.source_links import merge as merge_sources
from nexus.domain.transcript import HEARD_MARK, heard_line, tidy_transcript
from nexus.infra.llm.factory import text_of
from nexus.infra.pdf.text import PasswordNeeded, pdf_lines

log = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Button:
    label: str
    data: str


@dataclass(frozen=True, slots=True)
class Picture:
    """An image the user sent: its bytes, type, and a reference unique to it (a
    resent photo has the same one, so its receipt isn't logged twice)."""

    data: bytes
    mime_type: str
    ref: str


@dataclass(frozen=True, slots=True)
class Reply:
    text: str
    buttons: list[list[Button]] = field(default_factory=list)
    # The views the turn put on screen (ADR 0005), on the last reply of the turn; empty
    # unless views are switched on.
    views: tuple[ViewRef, ...] = ()
    # Set when a press answered its question: Telegram puts this over it, or takes it away.
    answered: Literal["replace", "remove"] | None = None


UNDO = Button("Undo", "act:undo")
MENU = [
    [Button("This month", "qa:summary"), Button("Who owes me", "qa:ious")],
    [Button("Undo last change", "act:undo"), Button("How to log", "qa:help")],
]
HELP = (
    "Just tell me what happened:\n"
    "• coffee 5.50\n"
    "• grab 12 yesterday\n"
    "• split dinner 90 with Ann and Ben\n"
    "• Ann paid me back 30\n"
    "• salary 4200\n"
    "Or send a photo: a receipt to log, or any screenshot or bill to ask me about.\n"
    "To sign in to the web app on a computer, send /web for a one-time link.\n"
    "Questions about your money? Just ask Nexus."
)
WELCOME = (
    "Hi, I'm Nexus, your personal assistant 👋 Just ask me anything about your money: tell "
    "me what you spent, split a bill, or check your month. What would you like to do?"
)


SLOW_DOWN = "That's a lot of messages at once. Give me a minute, then try again."
TOO_MANY_VOICE_NOTES = "That's a lot of voice notes. Give it a while, or type it instead."
NOT_HEARD = "I couldn't hear that right now — mind typing it?"
RECENT_MESSAGES = 3  # the newest, and two before it for context
# Added to the reply when a card number in what the user sent was cut down to its last four.
CARD_NOTE = "I only keep the last 4 digits of card numbers."


def _voiced_reply(reply: Reply) -> Reply:
    """``reply`` without emoji when the user of this turn chose none; the same reply else.
    Its buttons are as they were."""
    text = voice_cases.sent(reply.text)
    return reply if text == reply.text else replace(reply, text=text)


def _voiced(result: Any) -> Any:
    """What a channel method returns (a reply, a list of them or nothing) as it may leave
    for the user of this turn."""
    if isinstance(result, Reply):
        return _voiced_reply(result)
    if isinstance(result, list):
        return [_voiced_reply(r) if isinstance(r, Reply) else r for r in result]
    return result


def in_voice[F: Callable[..., Awaitable[Any]]](method: F) -> F:
    """For a method ``(self, actor, ...)`` that answers a channel with replies: open the
    user's voice scope for the call (read once, the first time a turn, a button or a note
    needs it: the prompt, the fixed wordings and the notes the turn keeps all read it from
    there) and, last of all, take the emoji out of every reply when the user chose none.
    This is the one place replies leave the agent for Telegram and the web chat alike; a
    method called from inside another (a button press that resolves a confirmation) joins
    the scope already open."""

    @functools.wraps(method)
    async def wrapper(self: Any, actor: UserId, *args: object, **kwargs: object) -> Any:
        if voice_cases.in_scope():
            return await method(self, actor, *args, **kwargs)
        with voice_cases.scope():
            replies = await method(self, actor, *args, **kwargs)
            await voice_cases.load(self._uow(), actor)  # a call that never needed it before
            return _voiced(replies)

    return cast(F, wrapper)


def _noted(replies: list[Reply], hid: bool) -> list[Reply]:
    """``replies`` with the card note ending the last one, once, when a card number was
    hidden. The rest of the reply, and its buttons, are as they were."""
    if not hid or any(CARD_NOTE in r.text for r in replies):
        return replies
    if not replies:
        return [Reply(CARD_NOTE)]
    last = replies[-1]
    return [*replies[:-1], replace(last, text=f"{last.text}\n\n{CARD_NOTE}")]


# Added to the reply, once, when chat used Invest or Travel for a user who had neither decided
# nor seen it in the menu: it is shown from now on.
MENU_NOTES = {
    MenuSection.INVEST: "I've added Invest to your menu.",
    MenuSection.TRAVEL: "I've added Travel to your menu.",
    MenuSection.HEALTH: "I've added Health to your menu.",
}


def _with_views(replies: list[Reply], shown: tuple[ViewRef, ...]) -> list[Reply]:
    """``replies`` with the turn's views on the last one."""
    return [*replies[:-1], replace(replies[-1], views=shown)] if shown else replies


def _menu_added(new: list[BaseMessage]) -> list[str]:
    """The note for each menu section this turn's tools turned on, in the order they were."""
    sections: list[MenuSection] = []
    for m in new:
        if isinstance(m, ToolMessage) and (value := m.additional_kwargs.get(MENU_ADDED)):
            section = MenuSection(value)
            if section not in sections:
                sections.append(section)
    return [MENU_NOTES[s] for s in sections]


def _with_notes(text: str, notes: list[str]) -> str:
    """``text`` with the menu notes as a short paragraph at its end."""
    return f"{text}\n\n" + "\n".join(notes) if notes else text


def _log_turn(seconds: float, new: list[BaseMessage], timer: TurnTimer) -> None:
    """How long a turn took and where the time went (building the context, the model,
    tools), how many model calls it made and which tools it used: enough to see what
    makes a reply slow, without anything the user said."""
    replies = [m for m in new if isinstance(m, AIMessage)]
    tools = [call["name"] for m in replies for call in m.tool_calls]
    log.log(
        logging.WARNING if seconds >= SLOW_TURN_SECONDS else logging.INFO,
        "turn took %.1fs (context %.1fs, model %.1fs, tools %.1fs): %d model calls, tools: %s",
        seconds,
        timer.context_ms / 1000,
        timer.model_ms / 1000,
        timer.tools_ms / 1000,
        len(replies),
        ", ".join(tools) or "none",
    )


class _NoRates:
    async def rate(self, base: str, quote: str, on: date) -> None:
        return None


# Tells the chat agent a receipt photo's total couldn't be read from the photo or its text.
_NO_TOTAL = (
    "The total couldn't be read from this receipt. Ask the user for the amount; "
    "don't offer to log it from the text below."
)
_NO_ENTRIES = Reply(
    "I couldn't find any bookings or plans with dates in that screenshot. Try a clearer "
    "one, or tell me the details."
)
# Which-trip questions sent for one screenshot; the rest wait on the Trips page.
ASK_AT_MOST = 3
_NO_POSITIONS = Reply(
    "I couldn't find any positions in that screenshot. Send your broker's Portfolio "
    "screen, with the tickers, quantities and average costs showing."
)


def _positions(read: ScreenshotHoldings) -> list[Position]:
    """The positions a screenshot showed clearly; anything unreadable is left out."""
    found = []
    for p in read.positions:
        try:
            found.append(
                Position(
                    clean_symbol(p.symbol),
                    clean_quantity(p.quantity or ""),
                    Money.of(p.average_cost or "", (p.currency or "USD").upper()),
                )
            )
        except NexusError:
            continue
    return found


class AgentService:
    def __init__(
        self,
        graph: CompiledStateGraph[Any, Any, Any, Any],
        uow: UowFactory,
        receipts: ReceiptReader | None,
        clock: Callable[[], datetime],
        archive: ReceiptStore | None = None,
        rates: RateSource | None = None,
        after_turn: Callable[[UserId, list[str], str], Awaitable[None]] | None = None,
        limiter: RateLimiter | None = None,
        holdings: HoldingsReader | None = None,
        trips: TripReader | None = None,
        looker: ImageLooker | None = None,
        primary_model: str | None = None,
        condense: Callable[[RunnableConfig], Awaitable[bool]] | None = None,
        speech: SpeechToText | None = None,
        receipt_text: ReceiptTextReader | None = None,
        demo: DemoGate | None = None,
        meals: MealReader | None = None,
        origin: str | None = None,
        views: bool = False,
    ) -> None:
        self._graph = graph
        # Views (ADR 0005): each turn keeps the views it shows, with its reply.
        self._views = views
        # The web app's origin, for buttons that open a page; None: no such buttons.
        self.origin = origin
        # Reads meal photos into foods and portions; None: a meal photo is read as before.
        self._meals = meals
        # Public-demo accounts' allowances and spend cap; None: not counted (tests, evals).
        self._demo = demo
        # Turns voice notes into text; None: voice notes aren't set up.
        self._speech = speech
        # The chat model's id: a turn answered by another model used the fallback.
        self._primary_model = primary_model
        # The first look at every image; None: images are read as receipts first.
        self._looker = looker
        # Reads screenshots of travel bookings and plans; None: they're read as receipts.
        self._trips = trips
        # Reads broker portfolio screenshots; None: photos are only read as receipts.
        self._holdings = holdings
        # For figures in the home currency; None leaves foreign amounts out.
        self._rates = rates
        self._uow = uow
        self._receipts = receipts
        # Reads a receipt from the look's text when the photo itself can't be read.
        self._receipt_text = receipt_text
        self._clock = clock
        # Where receipt photos are kept; None = they're read but not kept.
        self._archive = archive
        # Given the user's recent messages after each text turn (the memory writer's
        # job is queued from here); its failures never reach the user.
        self._after_turn = after_turn
        # Messages that reach the model, per user; None: no limit (tests, evals).
        self._limiter = limiter
        # Users who asked to stop their running turn (see request_stop); in memory.
        self._stops: set[UserId] = set()
        # One turn at a time per user; a turn reads and writes the user's thread.
        self._locks: defaultdict[UserId, asyncio.Lock] = defaultdict(asyncio.Lock)
        # Folds a long thread's old messages into its summary (AgentGraph.condense), in
        # the background after the reply; None: threads are never condensed (tests).
        self._condense = condense
        # Strong references: a task nobody holds can be collected before it finishes.
        self._background: set[asyncio.Task[None]] = set()

    def _config(self, actor: UserId) -> RunnableConfig:
        return {"configurable": {"thread_id": thread_id(actor), "user_id": str(actor)}}

    async def _pending(self, actor: UserId) -> tuple[str, str] | None:
        """The waiting confirmation's (id, summary), if any."""
        snapshot = await self._graph.aget_state(self._config(actor))
        for pending in snapshot.interrupts:
            value = pending.value if isinstance(pending.value, dict) else {}
            return pending.id, str(value.get("summary", "Confirm?"))
        return None

    async def _run(
        self,
        actor: UserId,
        payload: Any,
        on_step: StepSink | None = None,
        on_view: ViewSink | None = None,
    ) -> list[Reply]:
        # A turn is chat unless a voice note, photo or PDF started it.
        with costs.scope("chat", user=actor, keep=True):
            return await self._run_turn(actor, payload, on_step, on_view)

    def request_stop(self, actor: UserId) -> None:
        """Ask for the user's running turn to end at its next step. A model call already
        in flight finishes and no tool is interrupted: the turn then ends the way one that
        ran out of steps does, saying what it already changed, with Undo. The flag is
        in this process's memory, so it reaches a turn running in this process only (one
        worker, as deployed); a request with no turn running is dropped when the next turn
        starts."""
        self._stops.add(actor)

    async def _run_turn(
        self,
        actor: UserId,
        payload: Any,
        on_step: StepSink | None = None,
        on_view: ViewSink | None = None,
    ) -> list[Reply]:
        await voice_cases.load(self._uow(), actor)  # in the user's turn, so not before the lock
        config = self._config(actor)
        # By id, not position: a long conversation drops its oldest messages mid-turn.
        seen = {m.id for m in (await self._graph.aget_state(config)).values.get("messages", [])}
        started = clock.monotonic()
        timer = TurnTimer(self._primary_model)
        self._stops.discard(actor)  # a Stop from before this turn started isn't for it
        try:
            with progress.watching(
                on_step, lambda: actor in self._stops, views=self._views, on_view=on_view
            ):
                await self._graph.ainvoke(payload, {**config, "callbacks": [timer]})
                shown = tuple(await progress.finish_views())
        except Exception as exc:
            record_turn(clock.monotonic() - started, [], timer, error=type(exc).__name__)
            raise
        state = await self._graph.aget_state(config)
        new: list[BaseMessage] = [
            m for m in state.values.get("messages", []) if m.id is None or m.id not in seen
        ]
        _log_turn(clock.monotonic() - started, new, timer)
        record_turn(clock.monotonic() - started, new, timer)
        pending = await self._pending(actor)
        notes = _menu_added(new)
        if pending is not None:
            pid, summary = pending
            buttons = [[Button("Confirm", f"hitl:{pid}:y"), Button("Cancel", f"hitl:{pid}:n")]]
            return _with_views([Reply(_with_notes(summary, notes), buttons)], shown)
        self._condense_soon(actor)
        # The shared Undo reverses money and trips: a turn whose only writes have an Undo of
        # their own (a meal) doesn't get it.
        wrote = any(
            isinstance(m, AIMessage | ToolMessage)
            and m.additional_kwargs.get(WROTE)
            and not m.additional_kwargs.get(OWN_UNDO)
            for m in new
        )
        final = next(
            (m for m in reversed(new) if isinstance(m, AIMessage) and not m.tool_calls), None
        )
        text = strip_ids(text_of(final.content)) if final else ""
        # Buttons from this turn's tool results (e.g. a rule offer) and from the reply.
        sources = [m for m in new if isinstance(m, ToolMessage)] + ([final] if final else [])
        # Several web searches in a turn each bring source links: keep 3 in all.
        extra = [
            [Button(label, data) for label, data in row]
            for row in merge_sources(
                [(str(label), str(data)) for label, data in row]
                for m in sources
                for row in m.additional_kwargs.get(BUTTONS) or []
            )
        ]
        reply = Reply(_with_notes(text or "Done.", notes), extra + ([[UNDO]] if wrote else []))
        return _with_views([reply], shown)

    def _condense_soon(self, actor: UserId) -> None:
        """After a turn, condense the user's thread in the background: the summary is a
        model call, so the user never waits on it. It takes the user's lock, so it runs
        once this turn is over and a following turn waits for it, not the other way
        round. Its failures never reach the user."""
        if self._condense is None:
            return
        task = asyncio.create_task(self._condense_thread(actor, self._condense))
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _condense_thread(
        self, actor: UserId, condense: Callable[[RunnableConfig], Awaitable[bool]]
    ) -> None:
        try:
            async with self._locks[actor]:
                await condense(self._config(actor))
        except Exception:
            log.exception("could not condense the conversation; keeping it as is")

    async def drain(self) -> None:
        """Wait for background work started by earlier turns (for tests and shutdown)."""
        while self._background:
            await asyncio.gather(*self._background, return_exceptions=True)

    async def _decline_pending(self, actor: UserId) -> bool:
        if await self._pending(actor) is None:
            return False
        await self._graph.ainvoke(Command(resume={"approved": False}), self._config(actor))
        return True

    def _sent(self) -> str:
        """Now, for stamping a user's message: UTC, ISO, from the service clock."""
        return self._clock().astimezone(UTC).isoformat()

    def _over_limit(self, actor: UserId) -> bool:
        return self._limiter is not None and not self._limiter.allow("message", actor)

    async def _demo_refusal(
        self, actor: UserId, kind: Use, amount: int = 1, *, count: bool = True
    ) -> str | None:
        """For a public-demo account past its allowance of ``kind``, or when all demos have
        used the day's budget: what to tell them instead of calling a model. None for
        everyone else and for a demo with room."""
        if self._demo is None:
            return None
        return await self._demo.use(actor, kind, amount, count=count)

    async def _keep(
        self, actor: UserId, said: str | None, replies: list[Reply], ref: str | None
    ) -> None:
        """Keep this turn of the chat (the user's words and Nexus's replies) for the
        web chat to show again. Its failures never reach the user."""
        try:
            await voice_cases.load(self._uow(), actor)
            now = self._clock()
            channel = channel_of(ref) if ref else None
            lines = [ChatLine(actor, Speaker.USER, clip(said), channel, now)] if said else []
            lines += [
                ChatLine(
                    actor,
                    Speaker.NEXUS,
                    clip(voice_cases.sent(r.text)),
                    channel,
                    now,
                    views=[v.stored() for v in r.views] or None,
                )
                for r in replies
                if r.text.strip()
            ]
            async with self._uow() as tx:
                await tx.memory.add_chat(lines, CHAT_KEEP)
                await tx.commit()
        except Exception:
            log.exception("could not keep the chat")

    @as_actor
    @in_voice
    async def chat_pending(self, actor: UserId) -> Reply | None:
        """The confirmation waiting for an answer, with its buttons, if any."""
        pending = await self._pending(actor)
        if pending is None:
            return None
        pid, summary = pending
        buttons = [[Button("Confirm", f"hitl:{pid}:y"), Button("Cancel", f"hitl:{pid}:n")]]
        return Reply(summary, buttons)

    @as_actor
    @in_voice
    @costs.as_feature("chat")
    async def handle_text(
        self,
        actor: UserId,
        text: str,
        ref: str,
        on_step: StepSink | None = None,
        on_view: ViewSink | None = None,
    ) -> list[Reply]:
        """``on_step``, if given, is told as each tool starts and finishes (a short label,
        see ``progress``); ``on_view`` is told of each view the turn shows once it ends. The
        replies are the same with or without them."""
        text, hid = _hidden(text)
        refusal = await self._demo_refusal(actor, Use.MESSAGE)
        replies = (
            [Reply(refusal)]
            if refusal
            else await self._handle_text(actor, text, ref, on_step, on_view)
        )
        replies = _noted(replies, hid)
        await self._keep(actor, text, replies, ref)
        return replies

    async def _handle_text(
        self,
        actor: UserId,
        text: str,
        ref: str,
        on_step: StepSink | None = None,
        on_view: ViewSink | None = None,
    ) -> list[Reply]:
        if self._over_limit(actor):
            return [Reply(SLOW_DOWN)]
        async with self._locks[actor]:
            # A new message instead of a button press means "no" to a waiting confirmation.
            declined = await self._decline_pending(actor)
            if declined and kernel.is_termination(text):
                return [Reply("Cancelled. Nothing was changed.")]
            message = HumanMessage(
                content=text, additional_kwargs={REF: ref, SENT_AT: self._sent()}
            )
            replies = await self._run(actor, {"messages": [message]}, on_step, on_view)
            await self._remember(actor, ref)
            return replies

    @property
    def hears_voice(self) -> bool:
        return self._speech is not None

    @as_actor
    @in_voice
    @costs.as_feature("voice")
    async def handle_voice(
        self, actor: UserId, audio: bytes, mime: str, ref: str, *, forwarded: bool = False
    ) -> list[Reply]:
        """A voice note. What it says is handled exactly as if it were typed, except a
        forwarded one: that is someone else's words, quoted as data like text read from
        an image, so nothing is changed from it unless the user then asks. Raises
        RateLimited past 30 notes an hour. The audio is only transcribed: it is never kept
        or logged, and only the text goes on."""
        speech = self._speech
        if speech is None:
            return [Reply(speech_rules.NOT_SET_UP)]
        audio_format = speech_rules.audio_format(mime)
        if audio_format is None:
            return [Reply(speech_rules.UNSUPPORTED)]
        if len(audio) > speech_rules.MAX_BYTES:
            return [Reply(speech_rules.TOO_LONG)]
        refusal = await self._demo_refusal(actor, Use.VOICE)
        if refusal:
            return [Reply(refusal)]
        if self._limiter is not None and not self._limiter.allow("voice", actor):
            raise RateLimited(TOO_MANY_VOICE_NOTES)
        names = await known_people(self._uow(), actor)  # helps the model spell them
        try:
            heard = await speech.transcribe(audio, audio_format, names)
        except SpeechError as exc:
            log.warning("could not transcribe a voice note: %s", exc)
            return [Reply(NOT_HEARD)]
        finally:
            del audio  # nothing after this needs the recording
        user = await get_user(self._uow(), actor)
        transcript = tidy_transcript(heard.text, user.home_currency)
        if not transcript:
            return [Reply(speech_rules.UNCLEAR)]
        # After tidying, which would read a lone "1111" in a spending sentence as 11.11.
        transcript, hid = _hidden(transcript)
        if forwarded:
            look = ImageLook(
                ImageKind.OTHER, None, "A forwarded voice note, written out by speech-to-text",
                quoted(transcript, MAX_TEXT) or "",
            )  # fmt: skip
            replies = await self.ask_about(actor, [look], None, ref, label="[forwarded voice note]")
            said = f"{HEARD_MARK} [Forwarded voice note] {transcript}"
        else:
            replies = await self._handle_text(actor, transcript, ref)
            said = f"{HEARD_MARK} {transcript}"
            first = replies[0].buttons if replies else []
            changed = any(UNDO in row for row in first)
            asks = any(b.data.startswith("hitl:") for row in first for b in row)
            if replies and (changed or asks):
                # The turn changed something, or is about to once confirmed: show what was
                # understood, so a mishearing is seen at once (Undo or Cancel is right there).
                replies[0] = Reply(
                    f"{heard_line(transcript)}\n{replies[0].text}", replies[0].buttons
                )
        replies = _noted(replies, hid)
        await self._keep(actor, said, replies, ref)
        return replies

    async def _remember(self, actor: UserId, ref: str) -> None:
        """Hand the user's last few messages (their own words only) to ``after_turn``."""
        if self._after_turn is None:
            return
        try:
            state = await self._graph.aget_state(self._config(actor))
            said = [
                # Text read from an image is data, not the user's words: only the caption.
                str(m.additional_kwargs[IMAGE])
                if IMAGE in m.additional_kwargs
                else text_of(m.content)
                for m in state.values.get("messages", [])
                if isinstance(m, HumanMessage)
                and RECEIPT not in m.additional_kwargs
                and MEAL not in m.additional_kwargs
            ]
            await self._after_turn(actor, [t for t in said if t][-RECENT_MESSAGES:], ref)
        except Exception:
            log.exception("after-turn hook failed")

    @as_actor
    @in_voice
    async def handle_photo(
        self, actor: UserId, image: bytes, mime_type: str, caption: str | None, ref: str
    ) -> list[Reply]:
        return await self.handle_images(actor, [Picture(image, mime_type, ref)], caption, ref)

    @as_actor
    @in_voice
    @costs.as_feature("photo")
    async def handle_images(
        self, actor: UserId, pictures: list[Picture], caption: str | None, ref: str
    ) -> list[Reply]:
        caption, hid = _hidden_caption(caption)
        refusal = await self._demo_refusal(actor, Use.PHOTO, len(pictures))
        replies = (
            [Reply(refusal)]
            if refusal
            else await self._handle_images(actor, pictures, caption, ref)
        )
        replies = _noted(replies, hid)
        what = "a photo" if len(pictures) == 1 else f"{len(pictures)} photos"
        await self._keep(actor, f"[Sent {what}]{f' {caption}' if caption else ''}", replies, ref)
        return replies

    async def _handle_images(
        self, actor: UserId, pictures: list[Picture], caption: str | None, ref: str
    ) -> list[Reply]:
        """Photos or image files the user sent together, with their caption. Each is
        looked at first (what it is, and its text), then code routes it: receipts are
        logged, portfolio and trip screenshots read, and anything else (or a question
        about it) answered by the chat agent from what was read."""
        if (
            self._looker is None
            and self._receipts is None
            and self._holdings is None
            and self._trips is None
            and self._meals is None
        ):
            return [Reply("Reading photos isn't set up yet. Tell me what it says instead.")]
        if self._over_limit(actor):
            return [Reply(SLOW_DOWN)]
        # A caption that says it's a meal needs no first look: the photo goes to the meal
        # reader (only with the user's AI consent), not to another model first.
        by_caption = self._meals is not None and meal_caption(caption)
        seen = (
            [None] * len(pictures)
            if by_caption
            else await asyncio.gather(*(self._look(p, caption) for p in pictures))
        )
        looks = [_hidden_look(look) for look in seen]
        hid = any(a is not b for a, b in zip(looks, seen, strict=True))
        replies: list[Reply] = []
        to_chat: list[ImageLook] = []
        no_total: list[ImageLook] = []  # receipts whose total couldn't be read at all
        unread = 0
        for picture, look in zip(pictures, looks, strict=True):
            done = await self._read_as(
                actor,
                route(look, caption, meals=self._meals is not None),
                picture,
                look,
                caption,
                no_total,
            )
            if done is not None:
                replies += done
            elif look is not None:
                to_chat.append(look)
            else:
                unread += 1
        if to_chat:
            label = f"[{len(to_chat)} photos]" if len(to_chat) > 1 else "[photo]"
            if no_total:
                label += f" {_NO_TOTAL}"
            replies += await self.ask_about(actor, to_chat, caption, ref, label=label)
        elif unread and not replies:
            replies.append(Reply("I couldn't read that right now. Try again in a bit."))
        return _noted(replies, hid)

    async def _look(self, picture: Picture, caption: str | None) -> ImageLook | None:
        if self._looker is None:
            return None
        try:
            return await self._looker.look(picture.data, picture.mime_type, caption)
        except Exception:
            log.warning("couldn't look at an image", exc_info=True)
            return None

    async def _read_as(
        self,
        actor: UserId,
        where: Route,
        picture: Picture,
        look: ImageLook | None,
        caption: str | None,
        no_total: list[ImageLook],
    ) -> list[Reply] | None:
        """The structured read for this route; None when it goes to the chat agent
        instead (a question, another kind, or a reader that found nothing)."""
        said = caption or ""
        if where is Route.TRAVEL and self._trips is not None:
            asked = bool(TRAVEL_WORDS.search(said))
            found = await self._trip_photo(
                actor, picture.data, picture.mime_type, caption, asked=asked
            )
            return found if found is not None or look is not None else [_NO_ENTRIES]
        if where is Route.PORTFOLIO and self._holdings is not None:
            asked = bool(PORTFOLIO_WORDS.search(said))
            holding = await self._holdings_photo(
                actor, picture.data, picture.mime_type, asked=asked
            )
            if holding is not None:
                return [holding]
            return None if look is not None else [_NO_POSITIONS]
        if where is Route.MEAL and self._meals is not None:
            return await self._meal_photo(actor, picture, caption)
        if where is Route.RECEIPT and self._receipts is not None:
            return await self._receipt_photo(actor, picture, look, caption, no_total)
        return None

    async def _meal_photo(
        self, actor: UserId, picture: Picture, caption: str | None
    ) -> list[Reply] | None:
        """A meal photo: read into foods and portions (never nutrients), then asked about
        and confirmed in the graph. The photo only goes to the model with the master health
        consent and AI processing both on; without them nothing is sent and nothing read.
        None when the photo isn't a meal after all (the chat agent answers). The photo is
        not stored."""
        meals = self._meals
        if meals is None:  # pragma: no cover - routed only when set up
            return None
        if not await food_entry.ai_may_read(self._uow(), actor):
            return [Reply(food_entry.AI_OFF.removeprefix("Error: "))]
        try:
            user = await get_user(self._uow(), actor)
            today = self._clock().astimezone(ZoneInfo(user.timezone)).date()
            draft = await meals.read(picture.data, picture.mime_type, caption, today=today)
        except Exception:
            log.exception("meal photo reading failed")
            return [Reply("I couldn't read that photo right now. Tell me what you ate instead.")]
        if not draft.is_meal or not draft.items:
            return None
        async with self._locks[actor]:
            await self._decline_pending(actor)
            message = HumanMessage(
                content="[meal photo]" + (f" {caption}" if caption else ""),
                additional_kwargs={
                    MEAL: meal_photo.pending_from(draft, caption),
                    REF: picture.ref,
                    SENT_AT: self._sent(),
                },
            )
            return await self._run(actor, {"messages": [message]})

    @as_actor
    @in_voice
    @costs.as_feature("pdf")
    async def handle_pdf(
        self, actor: UserId, data: bytes, name: str, caption: str | None, ref: str
    ) -> list[Reply]:
        caption, hid = _hidden_caption(caption)
        refusal = await self._demo_refusal(actor, Use.PHOTO)
        replies = (
            [Reply(refusal)] if refusal else await self._handle_pdf(actor, data, name, caption, ref)
        )
        replies = _noted(replies, hid)
        said = f"[Sent {quoted(name, 80) or 'a PDF'}]{f' {caption}' if caption else ''}"
        await self._keep(actor, said, replies, ref)
        return replies

    async def _handle_pdf(
        self, actor: UserId, data: bytes, name: str, caption: str | None, ref: str
    ) -> list[Reply]:
        """A PDF the user sent (an invoice, a payslip, a booking): its text goes to the
        chat agent as quoted data. Statements are imported on the web instead."""
        if self._over_limit(actor):
            return [Reply(SLOW_DOWN)]
        try:
            lines = await asyncio.to_thread(pdf_lines, data)
        except PasswordNeeded:
            return [
                Reply(
                    "That PDF is locked. For a bank statement, use Import in the web app, "
                    "which asks for the password; otherwise send a screenshot."
                )
            ]
        except InvalidInput as exc:
            return [Reply(f"{str(exc).capitalize()}. Send a screenshot of it instead.")]
        text = quoted(" / ".join(lines), MAX_TEXT)
        if not text:
            return [Reply("There's no text in that PDF (it may be scanned). Send a photo of it.")]
        text, hid = _hidden(text)
        look = ImageLook(ImageKind.OTHER, None, f"A PDF file named {quoted(name, 80)}", text)
        return _noted(await self.ask_about(actor, [look], caption, ref, label="[PDF]"), hid)

    @as_actor
    @in_voice
    async def ask_about(
        self,
        actor: UserId,
        looks: list[ImageLook],
        caption: str | None,
        ref: str,
        *,
        label: str | None = None,
    ) -> list[Reply]:
        """The chat agent answers about images from what was read, quoted as data."""
        many = len(looks) > 1
        quotes = "\n".join(look.quote(n if many else None) for n, look in enumerate(looks, 1))
        label = label or (f"[{len(looks)} photos]" if many else "[photo]")
        content = f"{label}{f' {caption}' if caption else ''}\n{quotes}"
        async with self._locks[actor]:
            await self._decline_pending(actor)
            message = HumanMessage(
                content=content,
                additional_kwargs={REF: ref, IMAGE: caption or "", SENT_AT: self._sent()},
            )
            replies = await self._run(actor, {"messages": [message]})
        await self._remember(actor, ref)
        return replies

    async def _read_receipt(
        self,
        receipts: ReceiptReader,
        picture: Picture,
        look: ImageLook | None,
        caption: str | None,
        names: list[str],
        today: date,
    ) -> ReceiptDraft:
        """The receipt read from the photo; if that fails, from the text the first look
        took off it. Raises the photo's error when neither gives a total."""
        try:
            return await receipts.read(
                picture.data, picture.mime_type, caption, categories=names, today=today
            )
        except Exception as failure:
            reader = self._receipt_text
            if (
                reader is None
                or look is None
                or look.kind is not ImageKind.RECEIPT
                or not look.text
            ):
                raise
            log.warning("receipt photo read failed; trying the look's text", exc_info=True)
            try:
                draft = await reader.read_text(look.text, caption, categories=names, today=today)
            except Exception:
                log.warning("receipt read from the look's text failed", exc_info=True)
                raise failure from None
            if not draft.is_receipt or not draft.amount:
                raise failure from None
            return draft

    async def _receipt_photo(
        self,
        actor: UserId,
        picture: Picture,
        look: ImageLook | None,
        caption: str | None,
        no_total: list[ImageLook],
    ) -> list[Reply] | None:
        receipts = self._receipts
        if receipts is None:  # pragma: no cover - routed only when set up
            return None
        image, mime_type = picture.data, picture.mime_type
        try:
            names = [c.name for c in await list_categories(self._uow(), actor)]
            user = await get_user(self._uow(), actor)
            today = self._clock().astimezone(ZoneInfo(user.timezone)).date()
            draft = await self._read_receipt(receipts, picture, look, caption, names, today)
        except Exception:
            log.exception("receipt reading failed")
            if look is not None:
                no_total.append(look)
                return None  # the chat agent still has what was read, and says what's missing
            return [Reply("I couldn't read that photo right now. Type the amount instead.")]
        if draft.is_travel and self._trips is not None:
            # A ticket or booking with a price on it: its entries go on the trip.
            entries = await self._trip_photo(actor, image, mime_type, caption, asked=False)
            if entries is not None:
                return entries
        if look is None:
            # No first look: the receipt reader's hint decides, as before.
            if not draft.is_receipt and self._holdings is not None:
                found = await self._holdings_photo(actor, image, mime_type, asked=False)
                if found is not None:
                    return [found]
        elif not draft.is_receipt or not draft.amount:
            return None  # not a receipt after all: the chat agent answers from the look
        details = draft.model_dump()
        if look is not None and look.currency:
            if not details.get("currency"):
                details["currency"] = look.currency
            elif str(details["currency"]).upper() != look.currency:
                details["seen_currency"] = look.currency
        if not details.get("date"):  # none printed: the caption may say ("from yesterday")
            details["date"] = caption_date(caption, today)
        if self._archive is not None and draft.is_receipt and draft.amount:
            try:
                stored = await receipt_cases.stash(
                    self._uow(), self._archive, actor, image, mime_type, now=self._clock()
                )
                details["receipt_id"] = str(stored.id)
            except Exception:
                # Keeping the photo is a bonus; the expense can still be logged without it.
                log.exception("could not store a receipt photo")
        async with self._locks[actor]:
            await self._decline_pending(actor)
            message = HumanMessage(
                content="[receipt photo]" + (f" {caption}" if caption else ""),
                additional_kwargs={RECEIPT: details, REF: picture.ref, SENT_AT: self._sent()},
            )
            return await self._run(actor, {"messages": [message]})

    async def _trip_photo(
        self, actor: UserId, image: bytes, mime_type: str, caption: str | None, *, asked: bool
    ) -> list[Reply] | None:
        """A screenshot of bookings or plans put on the user's trips. None when it
        isn't one and the user didn't say it was."""
        # A caption naming a trip the user was added to puts the screenshot on that trip,
        # as the owner's, with its prices left out (a cost is the owner's money).
        shared = (
            await access_cases.shared_trip_named_in(
                self._uow, await get_user(self._uow(), actor), caption
            )
            if caption
            else None
        )
        try:
            result = await self.read_trip_screenshot(
                shared.owner_id if shared else actor,
                image,
                mime_type,
                caption,
                trip_id=shared.trip.id if shared else None,
                asked=asked,
                with_costs=shared is None,
                # The person chatting is who Undo is for, on a shared trip too.
                record=booking_cases.ChatEdit(uuid4(), actor, self._clock()),
            )
        except InvalidInput as exc:
            return [Reply(str(exc))] if asked else None
        if result is None:
            return None
        undoable = any(s.trip is not None for s in result.saved)
        replies = [Reply(booking_cases.describe_screenshot(result), [[UNDO]] if undoable else [])]
        if shared is not None:
            if result.saved:
                await access_cases.record(
                    self._uow(), shared.opened.access, "read a screenshot onto the itinerary",
                    now=self._clock(),
                )  # fmt: skip
            replies.append(
                Reply(
                    f"That's {shared.owner_label}'s trip, so I left out any prices: only "
                    f"{shared.owner_label} can add costs."
                )
            )
        asks = [s for s in result.saved if s.trip is None and s.ask]
        for saved in asks[:ASK_AT_MOST]:
            text, rows = booking_cases.which_trip(saved)
            replies.append(
                Reply(text, [[Button(b["label"], b["data"]) for b in row] for row in rows])
            )
        if len(asks) > ASK_AT_MOST:
            replies.append(Reply("The rest are on the Trips page, under Not on a trip yet."))
        return [r for r in replies if r.text]

    @property
    def reads_trip_screenshots(self) -> bool:
        return self._trips is not None

    @as_actor
    @costs.as_feature("photo")
    async def read_trip_screenshot(
        self,
        actor: UserId,
        image: bytes,
        mime_type: str,
        caption: str | None = None,
        *,
        trip_id: UUID | None = None,
        asked: bool = True,
        with_costs: bool = True,
        record: booking_cases.ChatEdit | None = None,
    ) -> booking_cases.FromScreenshot | None:
        """Read a screenshot of bookings or plans onto the user's trips (or onto
        ``trip_id``). None when it isn't one and the user didn't say it was;
        InvalidInput when nothing usable was found or it couldn't be read. Without
        ``with_costs`` any prices on it are dropped, not saved. With ``record`` (from chat)
        what lands on a trip is kept for Undo."""
        if self._trips is None:
            raise InvalidInput("reading screenshots isn't set up yet")
        caption = _hidden_caption(caption)[0]
        user = await get_user(self._uow(), actor)
        now = self._clock()
        try:
            shot = await self._trips.read(
                image, mime_type, caption, today=now.astimezone(ZoneInfo(user.timezone)).date()
            )
        except Exception as exc:
            log.exception("trip screenshot reading failed")
            raise InvalidInput(
                "I couldn't read that screenshot right now. Try again in a bit."
            ) from exc
        if not shot.is_travel and not asked:
            return None
        entries = drafts(shot)
        if not with_costs:
            entries = [(draft, None) for draft, _ in entries]
        if not entries:
            raise InvalidInput(_NO_ENTRIES.text)
        return await booking_cases.add_from_screenshot(
            self._uow(), user, entries, trip_id=trip_id, now=now, record=record
        )

    async def _holdings_photo(
        self, actor: UserId, image: bytes, mime_type: str, *, asked: bool
    ) -> Reply | None:
        """A broker screenshot read into positions, kept as a draft for the user to
        save. None when the image isn't one (and the user didn't say it was)."""
        try:
            proposal = await self.read_portfolio(actor, image, mime_type, asked=asked)
        except InvalidInput as exc:
            # Unasked, a photo that couldn't be read as a portfolio goes on as a receipt.
            return Reply(str(exc)) if asked else None
        if proposal is None:
            return None
        text = investment_cases.describe_proposal(proposal)
        if proposal.first or proposal.changes:
            draft = proposal.draft.id
            return Reply(
                text,
                [[Button("Save", f"hold:save:{draft}"), Button("Cancel", f"hold:skip:{draft}")]],
            )
        await investment_cases.discard_draft(self._uow(), actor, proposal.draft.id)
        return Reply(text)

    @property
    def reads_portfolios(self) -> bool:
        return self._holdings is not None

    @as_actor
    @costs.as_feature("photo")
    async def read_portfolio(
        self, actor: UserId, image: bytes, mime_type: str, *, asked: bool = True
    ) -> investment_cases.Proposal | None:
        """Read a broker screenshot into a draft for the user to save. None when it
        isn't one and the user didn't say it was; InvalidInput when nothing usable
        was found or it couldn't be read."""
        if self._holdings is None:
            raise InvalidInput("reading screenshots isn't set up yet")
        try:
            read = await self._holdings.read(image, mime_type)
        except Exception as exc:
            log.exception("portfolio screenshot reading failed")
            raise InvalidInput(
                "I couldn't read that screenshot right now. Try again in a bit."
            ) from exc
        if not read.is_portfolio and not asked:
            return None
        positions = _positions(read)
        if not positions:
            raise InvalidInput(_NO_POSITIONS.text)
        return await investment_cases.propose(self._uow(), actor, positions, now=self._clock())

    async def _holdings_button(self, actor: UserId, action: str, draft_id: str) -> Reply:
        """Save / Cancel on positions read from a screenshot."""
        try:
            found = UUID(draft_id)
        except ValueError:
            return Reply("I don't know that button.")
        try:
            if action == "save":
                saved = await investment_cases.save_draft(
                    self._uow(), actor, found, now=self._clock()
                )
                return Reply(
                    f"Saved {len(saved)} positions. They're on the Investment page in the web app."
                )
            if action == "skip":
                await investment_cases.discard_draft(self._uow(), actor, found)
                return Reply("OK, I've left your holdings as they were.")
        except NexusError as exc:
            return Reply(str(exc).capitalize() + ".")
        return Reply("I don't know that button.")

    @as_actor
    @in_voice
    async def resolve(self, actor: UserId, confirmation_id: str, approved: bool) -> list[Reply]:
        # Confirming runs the model again: a check, not a use (the message was counted).
        refusal = await self._demo_refusal(actor, Use.MESSAGE, 0, count=False)
        if refusal:
            return [Reply(refusal)]
        async with self._locks[actor]:
            pending = await self._pending(actor)
            if pending is None or pending[0] != confirmation_id:
                return [Reply("That confirmation has expired. Nothing was changed.")]
            return await self._run(actor, Command(resume={"approved": approved}))

    @as_actor
    @in_voice
    async def press(self, actor: UserId, data: str) -> list[Reply]:
        """A button press from any channel: confirmations, Undo and quick actions."""
        await voice_cases.load(self._uow(), actor)
        # Answers to the chat's own questions are part of the chat; buttons on
        # notifications (bills, emails, plan alerts) are not.
        if data.startswith("hitl:"):
            _, confirmation_id, choice = [*data.split(":"), "", ""][:3]
            replies = await self.resolve(actor, confirmation_id, choice == "y")
            await self._keep(actor, "Confirm" if choice == "y" else "Cancel", replies, None)
            return replies
        if data.startswith("meal:undo:"):
            replies = [await self._meal_undo(actor, data.removeprefix("meal:undo:"))]
            await self._keep(actor, "Undo", replies, None)
            return replies
        if data.startswith("food:fix-undo:"):
            replies = [await self._food_fix_undo(actor, data.removeprefix("food:fix-undo:"))]
            await self._keep(actor, "Undo", replies, None)
            return replies
        if data.startswith("weight:undo:"):
            replies = [await self._weight_undo(actor, data.removeprefix("weight:undo:"))]
            await self._keep(actor, "Undo", replies, None)
            return replies
        if data.startswith("profile:undo:"):
            replies = [await self._profile_undo(actor, data.removeprefix("profile:undo:"))]
            await self._keep(actor, "Undo", replies, None)
            return replies
        if data == "act:undo":
            replies = await self.quick_action(actor, "undo")
            await self._keep(actor, "Undo", replies, None)
            return replies
        if data.startswith("qa:"):
            return await self.quick_action(actor, data.removeprefix("qa:"))
        if data.startswith("salary:"):
            return [await self._salary_button(actor, data.removeprefix("salary:"))]
        if data.startswith("email:"):
            _, action, email_id = [*data.split(":"), "", ""][:3]
            return [await self._email_button(actor, action, email_id)]
        if data.startswith(found_cards.PREFIX):
            return [await self._card_button(actor, data.removeprefix(found_cards.PREFIX))]
        if data.startswith("rule:"):
            return [await self._rule_button(actor, data.removeprefix("rule:"))]
        if data.startswith("bill:"):
            _, action, occurrence_id = [*data.split(":"), "", ""][:3]
            return [await self._bill_button(actor, action, occurrence_id)]
        if data.startswith("sub:"):
            _, action, subscription_id = [*data.split(":"), "", ""][:3]
            return [await self._subscription_button(actor, action, subscription_id)]
        if data.startswith("hold:"):
            _, action, draft_id = [*data.split(":"), "", ""][:3]
            return [await self._holdings_button(actor, action, draft_id)]
        if data == health_menu.HEALTH_ON_DATA:
            return [await self._health_on(actor)]
        if data.startswith("run:cancel:"):
            return [await self._cancel_run(actor, data.removeprefix("run:cancel:"))]
        if data.startswith("plan:mute:"):
            return [await self._mute_plan(actor, data.removeprefix("plan:mute:"))]
        if data.startswith("workout:"):
            _, action, suggestion_id = [*data.split(":"), "", ""][:3]
            return await self._workout_button(actor, action, suggestion_id)
        if data.startswith("trip:research:"):
            return [await self._research_trip(actor, data.removeprefix("trip:research:"))]
        if data.startswith("trip:book:"):
            booking_id, _, trip_id = data.removeprefix("trip:book:").partition(":")
            return [await self._booking_trip(actor, booking_id, trip_id)]
        return [Reply("I don't know that button.")]

    async def _meal_undo(self, actor: UserId, meal_id: str) -> Reply:
        """Remove the one meal a meal's Undo button names, and nothing else."""
        try:
            found = UUID(meal_id)
        except ValueError:
            return Reply("I don't know that button.")
        try:
            await nutrition_cases.delete_meal(self._uow(), actor, found)
        except NotFound:
            return Reply("That meal is already gone.")
        return Reply("Removed.")

    async def _food_fix_undo(self, actor: UserId, token: str) -> Reply:
        """Put a food back as it was before the correction the button names, and forget the
        dish it taught Nexus (or put the old one back)."""
        if await user_foods_cases.undo_correction(self._uow(), actor, token, now=self._clock()):
            return Reply("Put it back as it was.")
        return Reply("That's too old to undo here. You can change your meal in Health.")

    async def _weight_undo(self, actor: UserId, sample_id: str) -> Reply:
        """Remove the one weigh-in a weight's Undo button names, and nothing else."""
        try:
            found = UUID(sample_id)
        except ValueError:
            return Reply("I don't know that button.")
        try:
            await health_cases.delete_sample(self._uow(), actor, found, now=self._clock())
        except NotFound:
            return Reply("That weigh-in is already gone.")
        return Reply("Removed.")

    async def _profile_undo(self, actor: UserId, token: str) -> Reply:
        """Put the profile back as it was before the change the button names."""
        if await health_cases.undo_profile(self._uow(), actor, token, now=self._clock()):
            return Reply("Put your profile back.")
        return Reply("That's too old to undo here. You can change your profile in Health.")

    async def _workout_button(self, actor: UserId, action: str, suggestion_id: str) -> list[Reply]:
        """Start / Shuffle on a suggested workout (see ``suggest_workout``)."""
        try:
            found = UUID(suggestion_id)
        except ValueError:
            return [Reply("I don't know that button.")]
        if action not in ("start", "shuffle"):
            return [Reply("I don't know that button.")]
        now = self._clock()
        if await gym_cases.consent(self._uow(), actor) is None:
            return [Reply(HEALTH_OFF.removeprefix("Error: "))]
        try:
            suggested = await coach_cases.suggestion(self._uow(), actor, found, now=now)
        except NotFound:
            return [Reply("That workout has expired. Ask me for a new one.")]
        if action == "shuffle":
            return await self.handle_text(
                actor, f"Give me a different {suggested.focus} workout", f"shuffle:{suggestion_id}"
            )
        link = app_link(self.origin, "/health/gym")
        buttons = [[Button("Open workout", link)]] if link else []
        try:
            await gym_cases.start_workout(
                self._uow(), actor, planned_slots=suggested.slots, now=now
            )
        except Conflict:
            return [
                Reply(
                    "You already have a workout open. Finish it first, then start this one.",
                    buttons,
                )
            ]
        title = workout_title(suggested.focus).lower()
        return [Reply(f"Started your {title}.", buttons)]

    async def _health_on(self, actor: UserId) -> Reply:
        """The Turn on Health button: the master consent and ai_processing in one tap."""
        await health_consent_cases.turn_on(self._uow(), actor, now=self._clock())
        return Reply("Health is on. Send me a food photo or ask for a workout.")

    async def _research_trip(self, actor: UserId, run_id: str) -> Reply:
        """Make it a trip, on the message with a trip's research."""
        try:
            found = UUID(run_id)
        except ValueError:
            return Reply("I don't know that button.")
        async with self._uow() as tx:
            user = await tx.ledger.get_user(actor)
        if user is None:  # pragma: no cover
            return Reply("I don't know who you are yet.")
        try:
            trip = await research_cases.make_trip(self._uow, user, found, now=self._clock())
        except NexusError as exc:
            return Reply(str(exc).capitalize() + ".")
        aside = f", setting aside {trip.set_aside} each payday" if trip.set_aside else ""
        budget = f", budget {trip.budget}" if trip.budget else ""
        return Reply(
            f"✈️ Trip saved: {trip.destination}, {trip.start:%d %b} to {trip.end:%d %b %Y}"
            f"{budget}{aside}. Change the dates or budget anytime on the trip page."
        )

    async def _booking_trip(self, actor: UserId, booking_id: str, trip_id: str) -> Reply:
        """Which trip a booking from email is for, on the question about it."""
        try:
            found = UUID(booking_id)
            trip = None if trip_id == "none" else UUID(trip_id)
        except ValueError:
            return Reply("I don't know that button.")
        try:
            booking, on = await booking_cases.attach(
                self._uow(), actor, found, trip, now=self._clock()
            )
        except NexusError as exc:
            return Reply(str(exc).capitalize() + ".")
        if on is None:
            return Reply(f"OK, {booking.draft.title} isn't for a trip.")
        return Reply(f"✈️ {booking.draft.title} is on your {on.destination} trip.")

    async def _mute_plan(self, actor: UserId, plan_id: str) -> Reply:
        """Stop alerts for this plan, on a plan alert."""
        try:
            await plan_cases.set_alerts(self._uow(), actor, UUID(plan_id), on=False)
        except ValueError:
            return Reply("I don't know that button.")
        except NexusError as exc:
            return Reply(str(exc).capitalize() + ".")
        return Reply("🔕 No more alerts for that plan. It's still tracked in your record.")

    async def _cancel_run(self, actor: UserId, run_id: str) -> Reply:
        """Cancel on a department job's progress message."""
        try:
            found = UUID(run_id)
        except ValueError:
            return Reply("I don't know that button.")
        try:
            before = await department_cases.get_run(self._uow(), actor, found)
            if before.finished:
                ended = "been cancelled" if before.status is RunStatus.CANCELLED else "finished"
                return Reply(f"{before.title} has already {ended}.")
            run = await department_cases.cancel_run(self._uow(), actor, found, now=self._clock())
        except NexusError as exc:
            return Reply(str(exc).capitalize() + ".")
        if run.status is not RunStatus.CANCELLED:  # pragma: no cover - finished in between
            return Reply(f"{run.title} has already finished.")
        return Reply(f"⏹ Cancelled {run.title}. Nothing more will run.")

    async def _subscription_button(self, actor: UserId, action: str, subscription_id: str) -> Reply:
        """Track it / No on a proposed subscription."""
        try:
            found = UUID(subscription_id)
        except ValueError:
            return Reply("I don't know that button.")
        now = self._clock()
        try:
            if action == "track":
                tracked = await subscription_cases.track(self._uow(), actor, found, now=now)
                return Reply(
                    f"Tracking {tracked.name}. I'll tell you if the price changes. "
                    "Your subscriptions are on the Budgets page."
                )
            if action == "skip":
                await subscription_cases.dismiss(self._uow(), actor, found, now=now)
                return Reply("OK, I won't ask about that one again.")
        except NexusError as exc:
            return Reply(str(exc).capitalize() + ".")
        return Reply("I don't know that button.")

    async def _salary_button(self, actor: UserId, data: str) -> Reply:
        """Payday check-in and usual-salary buttons. Each is the user's own answer."""
        action, _, rest = data.partition(":")
        user = await get_user(self._uow(), actor)
        now = self._clock()
        try:
            match action:
                case "log":
                    day = date.fromisoformat(rest)
                    tx = await salary_cases.log_payday_salary(self._uow, user, day, now=now)
                    return Reply(
                        phrase(Phrase.LOGGED_SALARY, voice_cases.current(), amount=tx.amount),
                        [[UNDO]],
                    )
                case "later":
                    return Reply("No problem. Tell me once it's in, like 'salary 5000'.")
                case "base":
                    amount, _, currency = rest.partition(":")
                    usual = Money.of(amount, currency)
                    await salary_cases.set_baseline(self._uow(), user, usual, now=now)
                    return Reply(f"Your usual salary is now {usual}.")
                case "keep":
                    return Reply("OK, I've kept your usual salary as it was.")
        except DuplicateSource:
            return Reply("Your salary for that payday is already logged.")
        except ValueError:
            pass
        except NexusError as exc:
            return Reply(str(exc).capitalize() + ".")
        return Reply("I don't know that button.")

    async def _email_button(self, actor: UserId, action: str, email_id: str) -> Reply:
        """Log it / Skip on a receipt found in the user's email, or the answers to the
        other questions about one (see ``email.question``)."""
        try:
            found = UUID(email_id)
        except ValueError:
            return Reply("I don't know that button.")
        user = await get_user(self._uow(), actor)
        repayment = {"log": None, "repay": True, "income": False}
        try:
            if action in repayment:
                tx = await email_cases.log_email(
                    self._uow, user, found, now=self._clock(), repayment=repayment[action]
                )
                if tx.direction is Direction.IN:
                    return Reply(await self._money_in(actor, tx), [[UNDO]], answered="replace")
                where = f" at {tx.counterparty}" if tx.counterparty else ""
                voice = voice_cases.current()
                text = phrase(Phrase.LOGGED_EXPENSE, voice, amount=tx.amount, where=where)
                return Reply(text, [[UNDO]], answered="replace")
            if action == "skip":
                await email_cases.skip_email(self._uow(), actor, found)
                return Reply(phrase(Phrase.SKIPPED, voice_cases.current()), answered="remove")
            if action == "move":
                moved = await email_cases.move_email(self._uow, user, found, now=self._clock())
                tx = moved.transaction
                side = "from" if tx.to_wallet_id != moved.wallet.id else "to"
                return Reply(
                    f"Logged a transfer of {tx.amount} {side} {moved.wallet.name}. It isn't "
                    "counted as spending or income.",
                    [[UNDO]],
                    answered="replace",
                )
            if action == "same":
                kept = await email_cases.same_payment(self._uow, user, found, now=self._clock())
                if kept is None:
                    return Reply(
                        "Got it, one payment. Answer the other email to log it, and only once.",
                        answered="replace",
                    )
                where = f" as {kept.counterparty}" if kept.counterparty else ""
                text = f"Got it, one payment: kept {kept.amount}{where}. Nothing added."
                return Reply(text, answered="replace")
        except DuplicateSource:
            return Reply("That email was already logged.")
        except NexusError as exc:
            return Reply(str(exc).capitalize() + ".")
        return Reply("I don't know that button.")

    async def _card_button(self, actor: UserId, data: str) -> Reply:
        """Keep / Remove on a card found in the user's bank emails, and Turn on / No thanks
        on the question about tracking which card paid."""
        action, _, rest = data.partition(":")
        if action == "track":
            if rest == "on":
                await found_cards.turn_on_tracking(self._uow(), actor)
                return Reply(
                    "Card tracking is on. From the next bank email I'll note which card paid. "
                    "You can turn it off in Settings."
                )
            await found_cards.decline_tracking(self._uow(), actor)
            return Reply("OK, I won't ask again. You can turn it on in Settings.")
        try:
            wallet_id = UUID(rest)
        except ValueError:
            return Reply("I don't know that button.")
        if action == "keep":
            return Reply("Kept. You can rename or edit it in Wallets.")
        if action != "remove":
            return Reply("I don't know that button.")
        try:
            removed = await found_cards.remove_found_card(self._uow, actor, wallet_id)
        except NotFound:
            return Reply("That card is already gone.")
        except InvalidInput:
            return Reply(
                "I couldn't remove that card safely, because other things use it. "
                "You can change or delete it in Wallets."
            )
        card = removed.wallet
        tagged = f" {removed.untagged} expense(s) no longer say which card paid."
        label = found_cards.card_label(card.issuer, card.last4 or "")
        return Reply(f"Removed {label}.{tagged if removed.untagged else ''}")

    async def _money_in(self, actor: UserId, tx: Transaction) -> str:
        """What logging money received did: a repayment says who still owes what."""
        who = tx.counterparty
        voice = voice_cases.current()
        if who is None:
            return phrase(Phrase.LOGGED_INCOME, voice, amount=tx.amount, source="")
        async with self._uow() as uow:
            settled = await uow.ledger.has_settlements_for_income(actor, tx.id)
        if not settled:
            return phrase(Phrase.LOGGED_INCOME, voice, amount=tx.amount, source=f" from {who}")
        left = await split_cases.list_open_ious(self._uow(), actor, participant_name=who)
        owed = ", ".join(str(i.outstanding) for i in left)
        status = f"{who} still owes {owed}." if left else f"{who} is all settled. 🎉"
        return f"Recorded {tx.amount} from {who} as paid back. {status}"

    async def _rule_button(self, actor: UserId, data: str) -> Reply:
        """The answer to a rule offer after a category correction."""
        action, _, transaction_id = data.partition(":")
        if action == "skip":
            return Reply("OK, just this once. Your rules are unchanged.")
        if action != "save":
            return Reply("I don't know that button.")
        try:
            tx_id = UUID(transaction_id)
        except ValueError:
            return Reply("I don't know that button.")
        user = await get_user(self._uow(), actor)
        try:
            change = await rule_cases.accept_suggestion(self._uow(), user, tx_id, now=self._clock())
        except NexusError as exc:
            return Reply(str(exc).capitalize() + ".")
        pattern, name = change.rule.pattern, change.category.name
        if not change.changed:
            return Reply(f"Your rule already files “{pattern}” under {name}.")
        if change.previous:
            return Reply(
                f"Changed: “{pattern}” now files under {name} instead of {change.previous.name}."
            )
        return Reply(f"Saved: new expenses from “{pattern}” will go under {name}.")

    async def _bill_button(self, actor: UserId, action: str, occurrence_id: str) -> Reply:
        """Mark paid / Snooze on a bill reminder. Nothing is paid: marking it paid logs
        the bill's amount as this month's expense, unless it's already in the ledger."""
        try:
            bill_id = await bill_cases.occurrence_bill(self._uow(), actor, UUID(occurrence_id))
        except ValueError:
            bill_id = None
        if bill_id is None:
            return Reply(
                "That reminder is out of date: it's already marked paid or done, or removed."
            )
        user = await get_user(self._uow(), actor)
        now = self._clock()
        try:
            if action == "paid":
                paid = await bill_cases.mark_paid(self._uow, user, bill_id, now=now)
                return Reply(paid.message(ZoneInfo(user.timezone)))
            if action == "snooze":
                view = await bill_cases.snooze(self._uow, user, bill_id, now=now)
                return Reply(f"OK, I'll remind you about {view.bill.name} again tomorrow.")
        except NexusError as exc:
            return Reply(str(exc).capitalize() + ".")
        return Reply("I don't know that button.")

    @as_actor
    @in_voice
    async def quick_action(self, actor: UserId, action: str) -> list[Reply]:
        """Buttons that don't need the model."""
        await voice_cases.load(self._uow(), actor)
        match action:
            case "menu":
                return [Reply("What would you like to do?", MENU)]
            case "start":
                return [Reply(WELCOME, MENU)]
            case "help":
                return [Reply(HELP)]
            case "undo":
                async with self._locks[actor]:
                    await self._decline_pending(actor)
                    try:
                        result = await undo_cases.undo_latest(self._uow(), actor)
                    except NexusError as exc:
                        return [Reply(str(exc).capitalize() + ".")]
                if isinstance(result, undo_cases.TripUndo):
                    return [Reply(result.message())]
                tx = result.transaction
                what = f"{tx.amount} {tx.counterparty}" if tx.counterparty else str(tx.amount)
                undone = phrase(
                    Phrase.UNDONE, voice_cases.current(), kind=result.undone.value, what=what
                )
                return [Reply(undone)]
            case "ious":
                ious = await split_cases.list_open_ious(self._uow(), actor)
                if not ious:
                    return [Reply("Nobody owes you anything.")]
                return [
                    Reply("\n".join(f"{i.split.participant_name}: {i.outstanding}" for i in ious))
                ]
            case "summary":
                return [await self._month_summary(actor)]
        return [Reply("I don't know that action.")]

    async def _month_summary(self, actor: UserId) -> Reply:
        user = await get_user(self._uow(), actor)
        tz = ZoneInfo(user.timezone)
        today = self._clock().astimezone(tz).date()
        start = datetime.combine(today.replace(day=1), time(), tzinfo=tz)
        end = datetime.combine(today + timedelta(days=1), time(), tzinfo=tz)
        rates = self._rates if self._rates is not None else _NoRates()
        summary = await tx_cases.summarize_in_home(self._uow(), rates, user, start, end)
        if not any(t.count or t.unconverted for t in summary.totals):
            return Reply("Nothing recorded this month yet.")
        lines = [f"{today:%B} so far:"]
        for t in summary.totals:
            if not t.count and not t.unconverted:
                continue
            line = f"{'Spent' if t.direction.value == 'out' else 'Received'} {t.total}"
            if t.unconverted:
                line += " (plus " + ", ".join(str(m) for m in t.unconverted) + " not converted)"
            lines.append(line)
        lines += [
            f"  {c.category_name or 'Uncategorised'}: {c.total}"
            for c in summary.spending_by_category[:6]
        ]
        return Reply("\n".join(lines))
