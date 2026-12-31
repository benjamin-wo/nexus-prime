"""Space suggestions in the chat (ADR 0009, plan Phase 4.2): the decision, run beside the turn and
shown after its reply.

``SuggestingService`` is the agent service with one thing added. When a user with spaces on says
something in the general chat (the web outside a space, Telegram), ``Suggesting`` decides, beside
the turn, whether it belongs in one of their spaces (``agent.space_suggestions``):

- file: the change is made through the same use case as ``update_space_items`` and one line is
  added after the reply, "Added to Spring 5k: 24:10.", with Undo and Open space. A cost the
  turn has just logged as an expense is filed as that expense (spent, and counted once); with
  none logged it is a planned cost;
- ask: one short question. Two spaces could hold it: a button for each, the likelier first, and
  No. One could, but it is not plain: "Add flowers, 30, to Sam's party?" with Yes and No;
- offer: "Want a space for this?" with Yes and Not now; Yes gives the usual ``make_space``
  preview with Create, and nothing is made without Create. When the words hold too little to
  make a space worth opening, Yes is handed to the agent as the user asking for one, so the same
  short questions are asked as for any request (skippable, and not about what they already
  said);
- silent: nothing is added.

Every suggestion also has "Don't suggest this". None of it may slow, change or fail the turn: the
decision starts when the turn does and is waited for for ``GRACE`` seconds after the reply, any
error or the end of that time is silence, and the reply the turn gave is returned as it was. The
logs and events hold no user text, only what was decided and which rule refused the rest.

Silent as well: the turn used a space tool or waits for a confirmation, the agent's reply asked the
user something (what they said next is an answer, not a new entry: "make it 450" after "which
one?"), the turn corrected or took back an earlier entry, the user has a space open, or the words
are not theirs (a forwarded message; an image, a PDF or text read from one never
reaches here). A question or offer waits on the shelf in this process for an hour, with the user's
own words for an offer, and is gone after a restart; the buttons then say it expired.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import partial
from typing import Any
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from nexus.agent import forwarded
from nexus.agent.graph import REF
from nexus.agent.service import AgentService, Button, Reply, in_voice
from nexus.agent.space_composer import NotASpace, Question, SpaceComposer, left_out
from nexus.agent.space_draft import DraftRefused, draft_to_space, is_bare, summarize_draft
from nexus.agent.space_suggestions import (
    SHOW_SUGGESTIONS,
    Asking,
    Decides,
    Decision,
    Filing,
    Offering,
    Plan,
    Silent,
    SpaceSuggester,
    limit_reason,
    skip_reason,
)
from nexus.agent.tools import space_common as common
from nexus.agent.tools import space_items
from nexus.agent.tools.core import ToolContext, UowFactory
from nexus.application import costs, ops
from nexus.application import gym as gym_cases
from nexus.application import space_suggestions as cases
from nexus.application.acting import as_actor
from nexus.application.features import SPACES, feature_on
from nexus.application.space_body import said as body_said
from nexus.application.space_body import screen_draft
from nexus.application.users import get_user
from nexus.domain.errors import NexusError
from nexus.domain.ledger import UserId
from nexus.domain.space_body import hidden_ids
from nexus.infra.llm.factory import build_space_suggester, text_of
from nexus.settings import Settings

log = logging.getLogger(__name__)

GRACE = 4.0  # seconds past the reply that a suggestion is still waited for
HELD_FOR = timedelta(hours=1)
HELD_MAX = 500
PREFIX = "space:sg:"
SPACE_TOOLS = frozenset(
    {"make_space", "update_space_items", "update_space", "read_space", "list_spaces", "close_space"}
)
# Tools that change or take back an entry already there: a message that did that was about the
# entry, so the figure in it is not a new one for a space.
CORRECTING_TOOLS = frozenset(
    {
        "edit_transaction",
        "delete_transaction",
        "restore_transaction",
        "undo_last_change",
        "combine_duplicate_transactions",
        "mark_as_move",
        "update_wallet",
    }
)

NO_SUGGEST = "Don't suggest this"
OFFER_TEXT = "Want a space for this?"
EXPIRED = "That has expired, so nothing was changed."
NOT_AGAIN = "OK, I won't suggest this again. You can undo that under Space suggestions in Settings."
NOT_FOR_NOW = "OK, I won't bring this up for a while."
LEFT = "OK, nothing was changed."
FAILED = "I couldn't add that, so nothing was changed."
# What the agent is told when an accepted offer is better asked about first: the user's own
# words, as a request, so make_space asks its starter questions (the "Please" keeps the
# message from being looked at for a suggestion of its own).
HAND_OVER = "Please make me a space for this: {request}"
type HandOver = Callable[[str], Awaitable[list[Reply]]]


# --- what is waiting for a button -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Held:
    """A question or an offer waiting for a tap. ``request`` is the user's own words, for the
    preview an offer's Yes makes; it lives in memory only, for the hour."""

    at: datetime
    plans: tuple[Plan, ...] = ()
    goal: str = ""
    subject: str = ""
    request: str = ""


class Shelf:
    """Held in this process, per user and key; used once."""

    def __init__(self) -> None:
        self._held: dict[tuple[UserId, str], Held] = {}

    def hold(self, user: UserId, held: Held) -> str:
        for stale in [k for k, h in self._held.items() if held.at - h.at > HELD_FOR]:
            del self._held[stale]
        while len(self._held) >= HELD_MAX:
            del self._held[next(iter(self._held))]
        key = uuid4().hex[:12]
        self._held[(user, key)] = held
        return key

    def get(self, user: UserId, key: str, now: datetime) -> Held | None:
        found = self._held.get((user, key))
        return found if found is not None and now - found.at <= HELD_FOR else None

    def take(self, user: UserId, key: str, now: datetime) -> Held | None:
        """The held one, and it is gone: a second tap finds nothing."""
        found = self.get(user, key, now)
        self._held.pop((user, key), None)
        return found


# --- wording ----------------------------------------------------------------------------------


def added(plan: Plan, quiet: bool = False) -> str:
    """What was filed. ``quiet`` (numbers-free, a body figure): the figure is not repeated."""
    title = plan.card.title
    match plan.do:
        case "tick":
            return f"Ticked off in {title}: {plan.item}."
        case "reply":
            return f"Noted in {title}: {plan.item} is {plan.status}."
        case "result" if quiet:
            return f"Added a check-in to {plan.item} in {title}."
        case _:
            return f"Added to {title}: {plan.summary()}."


def asked(plan: Plan, quiet: bool = False) -> str:
    """The question for a message that one space could hold: what would be added, and where."""
    title = plan.card.title
    match plan.do:
        case "result" if quiet:
            return f"Add this check-in to {plan.item} in {title}?"
        case "tick":
            return f"Mark {plan.item} as done in {title}?"
        case "reply":
            return f"Note that {plan.item} is {plan.status} in {title}?"
        case "cost":
            return f"Add {(plan.label or '').lower()}, {plan.value}, to {title}?"
        case _:
            return f"Add {plan.value} to {plan.item} in {title}?"


def _rows(rows: list[list[tuple[str, str]]]) -> list[list[Button]]:
    return [[Button(label, data) for label, data in row] for row in rows]


def _change(plan: Plan, paid: UUID | None = None) -> space_items.ItemChange:
    """``paid``: the logged expense a cost is for, which it is linked to instead of an amount."""
    item = str(plan.item_id) if plan.item_id else None
    match plan.do:
        case "result":
            return space_items.ItemChange(
                action="add", kind="result", measure=item, value=plan.value, on=plan.on
            )
        case "tick":
            return space_items.ItemChange(action="change", item=item, done=True)
        case "reply":
            status: Any = plan.status
            return space_items.ItemChange(action="change", item=item, status=status)
        case _ if paid is not None:
            return space_items.ItemChange(
                action="add", kind="cost", title=plan.label, transaction_id=str(paid)
            )
        case _:
            return space_items.ItemChange(
                action="add", kind="cost", title=plan.label, amount=plan.value
            )


# --- the suggestion itself --------------------------------------------------------------------


class Suggesting:
    """Decides, beside a turn, and shows what was decided after it. One for the app."""

    def __init__(
        self,
        suggester: Decides,
        uow: UowFactory,
        clock: Callable[[], datetime],
        *,
        composer: SpaceComposer | None = None,
        origin: str | None = None,
        show: bool | None = None,
        grace: float = GRACE,
    ) -> None:
        self._suggester = suggester
        self._uow = uow
        self._clock = clock
        self._composer = composer
        self._origin = origin
        self.shows = SHOW_SUGGESTIONS if show is None else show
        self._grace = grace
        self.shelf = Shelf()

    # --- beside the turn

    def begin(
        self, actor: UserId, text: str, ref: str, page_space: bool
    ) -> "asyncio.Task[Decision] | None":
        """Start deciding, or None when this turn gets no suggestion: no model is asked for a
        message the cheap checks refuse."""
        if forwarded.is_forwarded() or page_space or ref.startswith("shuffle:"):
            return None
        if skip_reason(text, has_spaces=True) is not None:
            return None
        task = asyncio.create_task(self._decide(actor, text))
        task.add_done_callback(_retrieved)
        return task

    async def _decide(self, actor: UserId, text: str) -> Decision:
        now = self._clock()
        user = await get_user(self._uow(), actor)
        if not await feature_on(self._uow(), True, actor, SPACES):
            return Silent("feature-off")
        state = await cases.read_state(self._uow(), user, now=now)
        if reason := limit_reason(state):
            return Silent(reason)
        consent = await gym_cases.consent(self._uow(), actor) is not None
        cards = await cases.cards(self._uow, actor, now=now, blocked=state.never_spaces)
        today: date = now.astimezone(ZoneInfo(user.timezone)).date()
        with costs.scope("space_suggestion", user=actor):
            return await self._suggester.decide(
                text,
                cards,
                today=today,
                currency=user.home_currency,
                state=state,
                consent=consent,
            )

    async def finish(
        self,
        task: "asyncio.Task[Decision]",
        actor: UserId,
        text: str,
        quiet: Callable[[], Awaitable[bool]],
    ) -> list[Reply]:
        """What to add after the turn's reply: nothing unless the decision is in, is not silent,
        and the turn itself left room for it. Never raises."""
        started = asyncio.get_running_loop().time()
        try:
            decision = await asyncio.wait_for(task, self._grace)
            if isinstance(decision, Silent):
                self._event(decision, started, shown=False)
                return []
            if await quiet():
                self._event(Silent("turn"), started, shown=False)
                return []
            if not self.shows:
                self._event(decision, started, shown=False)
                return []
            replies = await self._show_it(actor, decision, text)
            self._event(decision, started, shown=bool(replies))
            return replies
        except TimeoutError:
            self._event(Silent("timeout"), started, shown=False)
        except Exception as exc:  # whatever went wrong, the turn's reply stands as it was
            log.warning("space suggestion dropped: %s", type(exc).__name__)
            self._event(Silent("error"), started, shown=False)
        return []

    @staticmethod
    def _event(decision: Decision, started: float, *, shown: bool) -> None:
        name = type(decision).__name__.lower()
        ms = (asyncio.get_running_loop().time() - started) * 1000
        ops.emit(
            "space_suggestion",
            name,
            ms=ms,
            shown=shown,
            reason=decision.reason if isinstance(decision, Silent) else None,
            calls=decision.model_calls,
            removed=",".join(decision.removed) if isinstance(decision, Silent) else None,
        )

    # --- showing

    async def _show_it(self, actor: UserId, decision: Decision, text: str) -> list[Reply]:
        now = self._clock()
        match decision:
            case Filing(plan):
                await cases.record_shown(self._uow(), actor, now=now)
                reply = await self._apply(actor, plan, text, now, now, quiet_on_nothing=True)
                return [reply] if reply else []
            case Asking(plans):
                await cases.record_shown(self._uow(), actor, now=now)
                key = self.shelf.hold(actor, Held(now, plans))
                if len(plans) == 1:
                    rows = [
                        [Button("Yes", f"{PREFIX}p:{key}:0"), Button("No", f"{PREFIX}x:{key}")],
                        [Button(NO_SUGGEST, f"{PREFIX}d:{key}")],
                    ]
                    return [Reply(asked(plans[0], await self._quiet(actor, plans[0])), rows)]
                first, second = plans
                rows = [
                    [
                        Button(first.card.title[:30], f"{PREFIX}p:{key}:0"),
                        Button(second.card.title[:30], f"{PREFIX}p:{key}:1"),
                    ],
                    [Button("No", f"{PREFIX}x:{key}"), Button(NO_SUGGEST, f"{PREFIX}d:{key}")],
                ]
                question = f"Which space is this for: {first.card.title} or {second.card.title}?"
                return [Reply(question, rows)]
            case Offering(goal, subject, _):
                await cases.record_shown(self._uow(), actor, now=now)
                key = self.shelf.hold(actor, Held(now, goal=goal, subject=subject, request=text))
                rows = [
                    [Button("Yes", f"{PREFIX}y:{key}"), Button("Not now", f"{PREFIX}n:{key}")],
                    [Button(NO_SUGGEST, f"{PREFIX}d:{key}")],
                ]
                return [Reply(OFFER_TEXT, rows)]
        return []

    async def _apply(
        self,
        actor: UserId,
        plan: Plan,
        text: str,
        now: datetime,
        shown: datetime,
        *,
        quiet_on_nothing: bool,
    ) -> Reply | None:
        """File ``plan`` through the use case behind ``update_space_items``. None when nothing
        was different and ``quiet_on_nothing``. ``shown``: when the turn it came from ended. A
        cost the turn logged as an expense is filed as that expense, so it counts as spent."""
        user = await get_user(self._uow(), actor)
        ctx = ToolContext(user, self._uow, now, origin=self._origin, message=text)
        paid = None
        if plan.do == "cost" and plan.value:
            paid = await cases.just_paid(self._uow(), actor, Decimal(plan.value), now=shown)
        args = space_items.ItemsArgs(space=str(plan.card.id), changes=[_change(plan, paid)])
        result = await space_items.run(ctx, args)
        if not result.wrote:
            return None if quiet_on_nothing else Reply(LEFT)
        rows = _rows(result.buttons or [])
        rows.append([Button(NO_SUGGEST, f"{PREFIX}f:{plan.card.id}")])
        return Reply(added(plan, await self._quiet(actor, plan)), rows)

    async def _quiet(self, actor: UserId, plan: Plan) -> bool:
        """Whether the plan files a body figure for a user in numbers-free mode, so the chat
        does not repeat it."""
        if plan.do != "result" or plan.item_id is None:
            return False
        uow = self._uow()
        async with uow:
            profile = await uow.health.get_profile(actor)
        if not (profile and profile.numbers_free):
            return False
        hidden = hidden_ids(plan.card.items, tracks_body=plan.card.body)
        return plan.item_id in hidden

    # --- the buttons

    async def press(self, actor: UserId, data: str, hand_over: HandOver) -> tuple[str, list[Reply]]:
        """A tap on one of the buttons above. Returns what the tap says in the chat and the
        replies. One that cannot be honoured (expired, used, not theirs) says so in a sentence
        and changes nothing. ``hand_over`` runs a turn of the agent with the words it is given."""
        _, _, action, rest = [*data.split(":", 3), "", ""][:4]
        said = {
            "p": "",
            "x": "No",
            "d": NO_SUGGEST,
            "y": "Yes",
            "n": "Not now",
            "f": NO_SUGGEST,
        }.get(action, "")
        now = self._clock()
        try:
            if not await feature_on(self._uow(), True, actor, SPACES):
                return said, [Reply("That is not available.")]
            return await self._pressed(actor, action, rest, now, said, hand_over)
        except NexusError as exc:
            return said, [Reply(str(exc).rstrip(".") + ".")]
        except Exception as exc:
            log.warning("space suggestion button failed: %s", type(exc).__name__)
            return said, [Reply(FAILED)]

    async def _pressed(
        self, actor: UserId, action: str, rest: str, now: datetime, said: str, hand_over: HandOver
    ) -> tuple[str, list[Reply]]:
        key, _, extra = rest.partition(":")
        if action == "f":  # on a filed line: stateless, the space is the key
            await cases.never_spaces(self._uow(), actor, [UUID(rest)], now=now)
            return said, [Reply(NOT_AGAIN)]
        held = self.shelf.take(actor, key, now)
        if held is None:
            return said, [Reply(EXPIRED)]
        if action == "x":
            return said, [Reply(LEFT)]
        if action == "d":
            if held.plans:
                ids: list[UUID] = list({p.card.id for p in held.plans})
                await cases.never_spaces(self._uow(), actor, ids, now=now)
            else:
                await cases.never_subject(self._uow(), actor, held.subject, now=now)
            return said, [Reply(NOT_AGAIN)]
        if action == "n":
            await cases.not_now(self._uow(), actor, held.subject, now=now)
            return said, [Reply(NOT_FOR_NOW)]
        if action == "y":
            preview = await self._preview(actor, held, now)
            if preview is None:
                return said, await hand_over(HAND_OVER.format(request=held.request))
            return said, [preview]
        if action == "p" and extra.isdigit() and int(extra) < len(held.plans):
            plan = held.plans[int(extra)]
            reply = await self._apply(actor, plan, "", now, held.at, quiet_on_nothing=False)
            return ("Yes" if len(held.plans) == 1 else plan.card.title), [reply or Reply(LEFT)]
        return said, [Reply("I don't know that button.")]

    async def _preview(self, actor: UserId, held: Held, now: datetime) -> Reply | None:
        """Yes on an offer: the preview ``make_space`` gives, with Create and Not now. Nothing
        is made until Create. None when it is for the agent to ask first, as ``make_space`` does:
        the words need one more thing said, or would open a nearly empty space."""
        if self._composer is None:
            return Reply("I can't make a space just now.")
        user = await get_user(self._uow(), actor)
        today = now.astimezone(ZoneInfo(user.timezone)).date()
        found = (
            await self._composer.compose(held.request, today=today, currency=user.home_currency)
        ).result
        if isinstance(found, NotASpace):
            return Reply("I couldn't see a space in that, so I haven't made one.")
        if isinstance(found, Question):
            return None
        try:
            made = draft_to_space(
                found, user_id=actor, currency=user.home_currency, today=today, now=now
            )
        except DraftRefused:
            return Reply("I couldn't make a space from that.")
        if found.tracks_body and await gym_cases.consent(self._uow(), actor) is None:
            return Reply(
                "That would keep track of your body, which needs your Health agreement first. "
                "Agree to it in the Health section of the app, then ask me again."
            )
        if is_bare(found):
            return None
        # Health's weight-loss gates: a target they refuse is left off before the preview.
        kept, left = await screen_draft(self._uow(), actor, made.space, made.items, now=now)
        key = common.SHELF.hold(actor, common.Pending(made.space, tuple(kept), now, left))
        card = summarize_draft(found, today=today, currency=user.home_currency)
        if left:
            card += f"\n{body_said(left)}"
        if missing := left_out(found, held.request, today):
            card += f"\nNot in it: {', '.join(missing)}. Tell me if it should be."
        rows = [[Button("Create", f"space:new:{key}"), Button("Not now", f"space:no:{key}")]]
        return Reply(f"{card}\nNothing is made until you tap Create.", rows)


def asks(reply: str) -> bool:
    """Whether a reply asks the user something (so what they say next answers it)."""
    return "?" in reply or "\uff1f" in reply


async def _nothing(after: Awaitable[list[Reply]]) -> None:
    await after


def _retrieved(task: "asyncio.Task[Any]") -> None:
    """Looks at a finished task's outcome so a failure nobody waited for is not logged as
    never retrieved."""
    if not task.cancelled():
        task.exception()


# --- the service ------------------------------------------------------------------------------


class SuggestingService(AgentService):
    """``AgentService``, with space suggestions after a text turn when ``suggesting`` is given.
    Without it every method is the parent's own, so a deployment with spaces off answers exactly
    as before."""

    def __init__(self, *args: Any, suggesting: Suggesting | None = None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._suggesting = suggesting

    async def _handle_text(
        self,
        actor: UserId,
        text: str,
        ref: str,
        on_step: Any = None,
        on_view: Any = None,
        page: Any = None,
    ) -> list[Reply]:
        suggesting = self._suggesting
        task = None
        if suggesting is not None:
            try:
                task = suggesting.begin(actor, text, ref, bool(page and page.space_id))
            except Exception as exc:  # starting it never costs the turn
                log.warning("space suggestion not started: %s", type(exc).__name__)
        try:
            replies = await super()._handle_text(actor, text, ref, on_step, on_view, page)
        except BaseException:
            if task is not None:
                task.cancel()
            raise
        if task is None or suggesting is None:
            return replies

        async def quiet() -> bool:
            return await self._turn_left_no_room(actor, ref)

        after = suggesting.finish(task, actor, text, quiet)
        if suggesting.shows:
            return [*replies, *await after]
        # Only recorded: the reply never waits for a decision nobody will see.
        recording = asyncio.create_task(_nothing(after))
        self._background.add(recording)
        recording.add_done_callback(self._background.discard)
        return replies

    async def _turn_left_no_room(self, actor: UserId, ref: str) -> bool:
        """Whether this turn did something with spaces itself (so a suggestion would repeat or
        contradict it), waits for a confirmation, or cannot be found."""
        if await self._pending(actor) is not None:
            return True
        state = await self._graph.aget_state(self._config(actor))
        messages: list[BaseMessage] = state.values.get("messages", [])
        start = next(
            (
                i
                for i in range(len(messages) - 1, -1, -1)
                if isinstance(messages[i], HumanMessage)
                and messages[i].additional_kwargs.get(REF) == ref
            ),
            None,
        )
        if start is None:
            return True
        for m in messages[start + 1 :]:
            if isinstance(m, ToolMessage) and m.name in SPACE_TOOLS | CORRECTING_TOOLS:
                return True
            if isinstance(m, AIMessage):
                for tool_call in m.tool_calls:
                    named = tool_call["name"]
                    if named in SPACE_TOOLS | CORRECTING_TOOLS or (
                        named == "load_skill" and tool_call["args"].get("name") == SPACES
                    ):
                        return True
        final = next(
            (
                m
                for m in reversed(messages[start + 1 :])
                if isinstance(m, AIMessage) and not m.tool_calls
            ),
            None,
        )
        return final is not None and asks(text_of(final.content))

    async def press(self, actor: UserId, data: str) -> list[Reply]:
        if self._suggesting is None or not data.startswith(PREFIX):
            return await super().press(actor, data)
        return await self._suggestion_press(actor, data, self._suggesting)

    @as_actor
    @in_voice
    async def _suggestion_press(
        self, actor: UserId, data: str, suggesting: Suggesting
    ) -> list[Reply]:
        said, replies = await suggesting.press(actor, data, partial(self._asked_for_space, actor))
        await self._keep(actor, said or None, replies, None)
        return replies

    @costs.as_feature("chat")
    async def _asked_for_space(self, actor: UserId, text: str) -> list[Reply]:
        """A turn of the agent for words the user has not typed: the button they tapped said
        them. Kept by the caller as the tap, not as these words."""
        return await self._handle_text(actor, text, f"space-offer:{uuid4().hex[:12]}")


# --- for the app's wiring ---------------------------------------------------------------------


def suggesting_for(
    settings: Settings,
    model: BaseChatModel,
    uow: UowFactory,
    clock: Callable[[], datetime],
) -> Suggesting | None:
    """The app's suggestions: None unless ``SPACES_ENABLED``, so nothing runs without it."""
    if not settings.spaces_enabled:
        return None
    quick = build_space_suggester(settings, model)
    return Suggesting(
        SpaceSuggester(quick),
        uow,
        clock,
        composer=SpaceComposer(model),
        origin=settings.public_origin,
    )
