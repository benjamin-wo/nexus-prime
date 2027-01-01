"""Spaces: the use cases, the one place that holds the rules (ADR 0009, plan step 3.3).

The web API (``channels/web/spaces_api.py``) and Prime's tools (step 3.6) both call these, so a
rule is written once. What does not need the database is ``domain/spaces.py`` and
``domain/space_blocks.py``; what only the database can settle (the 20 active spaces, the 200
items, a linked transaction) is in the repository. What lives here:

- **No model call.** Opening a space reads rows and draws them in code.
- **Every change returns an Undo that restores exactly that change.** The recipe is kept under a
  single-use token for 24 hours (``space_changes``). Several changes made in one go are undone
  together, all or none, in one transaction (``undo_group``). Undo checks that the thing it would
  restore is still as the change left it, and refuses with a plain sentence when it is not, so it
  never overwrites a later change. A change to a title does not stop Undo of an earlier new task.
- **The same ``op_id`` changes things once**, also when two requests arrive at the same moment:
  the id is held (an advisory lock) until the transaction ends, so the second request finds the
  first's record and answers with it.
- **Someone else's space, item or token reads as not found.**
- **A space that tracks the body needs Health consent** to create, change or show: without it
  ``ConsentRequired`` (HTTP 403) says so in one sentence. Deleting never needs consent, and the
  list leaves such spaces out.
- **A space is drawn with the user's own today and currency.**

Nothing a user wrote is put in a log or an error sentence: refusals name the field and the rule.
The Undo recipes hold copies of what changed, so they stay out of ``repr``.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from nexus.application.health_consent import require_consent
from nexus.application.ports import UnitOfWork
from nexus.application.space_body import LeftOff, refuse_new_target, screen_items
from nexus.application.space_match import CLOSE, share, word_set
from nexus.application.space_ports import ChangeRecord, SpaceUnitOfWork
from nexus.application.space_undo import (
    CANT_UNDO,
    CANT_UNDO_START,
    EDITABLE,
    FIELD_WORD,
    NOTHING_UNDONE,
    data_json,
    field_recipe,
    field_value,
    find,
    restore_added_layout,
    restore_fields,
    snapshot,
    undo_added,
    undo_edited,
    undo_removed,
)
from nexus.domain.blocks import Layout, LayoutError, Look, validate_layout
from nexus.domain.errors import Conflict, ConsentRequired, InvalidInput, NotFound
from nexus.domain.ledger import User, UserId
from nexus.domain.money import Money
from nexus.domain.space_block_shapes import PlanPay, RenderedBlock
from nexus.domain.space_blocks import RenderContext, goal_text, render_space
from nexus.domain.space_body import figure_ids
from nexus.domain.space_hidden import censor, hide_blocks, redact, unredact
from nexus.domain.space_plans import plan_pays
from nexus.domain.space_progress import Finish, progress
from nexus.domain.spaces import (
    CostData,
    Item,
    ItemId,
    MeasureData,
    Space,
    SpaceId,
    SpaceStatus,
    archive,
    block_items,
    edit_item,
    edit_space,
    ids_removed_with,
    layout_showing,
    new_item,
    parse_item,
    unarchive,
)

UNDO_WINDOW = timedelta(hours=24)  # how long an Undo token works
RECORD_KEPT = timedelta(days=7)  # how long a request id is remembered
MAX_SIMILAR = 3

KEEP: Any = object()  # "leave this field as it is" in ``SpaceEdit``

_NOT_FOUND = "That space was not found."
_NO_ITEM = "That item was not found."
_STALE = "This space changed since you opened it. Reload it and try again."
_NEEDS_CONSENT = (
    "This space keeps track of your body, so it needs your Health agreement first. "
    "Turn on Health in Settings, then try again."
)
_OP_REUSED = "That request id was already used for a different change."


# --- what the use cases answer with -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SpaceRow:
    """A space in the user's list."""

    space: Space
    goal_text: str | None  # how far off the goal date is, in the user's own today


@dataclass(frozen=True, slots=True)
class SpaceView:
    """A space opened: the space, its items and the blocks drawn from them, finished."""

    space: Space
    items: tuple[Item, ...]
    blocks: list[RenderedBlock]
    today: date  # the user's own day
    goal_text: str | None
    plans: Mapping[str, PlanPay] = field(default_factory=dict)  # each plan that has payments
    pace: str | None = None  # "will I make it?", one finished sentence, or None (space_progress)
    finish: Finish | None = None  # reached, or the date passed (space_progress)
    # Numbers-free: the items whose figures are hidden (their blocks and items are already
    # drawn without them), and whether free text was cleared of figures too.
    hidden: frozenset[UUID] = frozenset()
    numbers_hidden: bool = False


@dataclass(frozen=True, slots=True)
class Undo:
    token: str
    label: str


@dataclass(frozen=True, slots=True)
class Change:
    """What a change did: the space as it is now, the Undo that restores exactly that change
    (None when the change did nothing, or has been undone or has expired) and the ids of the
    items it touched, and any target of the body left off (``held``)."""

    view: SpaceView
    undo: Undo | None
    changed: tuple[ItemId, ...]
    held: tuple[LeftOff, ...] = ()  # loss targets left off a new space (Health's gates, space_body)


@dataclass(frozen=True, slots=True)
class Deleted:
    linked_kept: int  # linked transactions: they stay in the ledger


@dataclass(frozen=True, slots=True)
class Match:
    space: Space
    score: float  # the share of the shorter set of words that both have, 0 to 1


@dataclass(frozen=True, slots=True)
class SpaceEdit:
    """The fields of a space to change; a field left at ``KEEP`` stays as it is. ``layout`` is
    the whole new layout (a ``Layout`` or what the model sent)."""

    title: str = KEEP
    look: Look = KEEP
    goal_date: date | None = KEEP
    budget: Money | None = KEEP
    tracks_body: bool = KEEP
    layout: Layout | Mapping[str, Any] = KEEP


# --- small helpers ----------------------------------------------------------------------------


def _work(uow: UnitOfWork) -> SpaceUnitOfWork:
    # ``UnitOfWork`` is at its size limit (see space_ports.py), so the repositories live on the
    # SQL unit of work and are named here, not on the protocol.
    return cast(SpaceUnitOfWork, uow)


async def _user(work: SpaceUnitOfWork, user_id: UserId) -> User:
    user = await work.ledger.get_user(user_id)
    if user is None:
        raise NotFound("That account was not found.")
    return user


def _today(user: User, now: datetime) -> tuple[ZoneInfo, date]:
    zone = ZoneInfo(user.timezone)
    return zone, now.astimezone(zone).date()


async def _has_consent(work: SpaceUnitOfWork, user_id: UserId) -> bool:
    try:
        await require_consent(work, user_id, None)
    except ConsentRequired:
        return False
    return True


async def _gate(work: SpaceUnitOfWork, user_id: UserId, space: Space) -> None:
    """A space that tracks the body is health data: Health consent first."""
    if space.tracks_body and not await _has_consent(work, user_id):
        raise ConsentRequired(_NEEDS_CONSENT)


async def _own_space(
    work: SpaceUnitOfWork, user_id: UserId, space_id: SpaceId, *, lock: bool = False
) -> Space:
    space = await work.spaces.get(user_id, space_id, lock=lock)
    if space is None:
        raise NotFound(_NOT_FOUND)
    return space


async def _view(
    work: SpaceUnitOfWork, user: User, space: Space, items: Sequence[Item], now: datetime
) -> SpaceView:
    zone, today = _today(user, now)
    linked = {
        i.data.transaction_id
        for i in items
        if isinstance(i.data, CostData) and i.data.transaction_id is not None
    }
    ledger = await work.spaces.linked_amounts(user.id, linked)
    times = await work.spaces.linked_times(user.id, linked)
    paid_on = {k: v.astimezone(zone).date() for k, v in times.items()}
    ctx = RenderContext(
        today=today, zone=zone, home_currency=user.home_currency, ledger=ledger, paid_on=paid_on
    )
    # In numbers-free mode a space shows no weight, measurement, calorie or macro figure: not
    # in its blocks, items, pace or recap (``domain/space_hidden``).
    profile = await work.health.get_profile(user.id)
    free = bool(profile and profile.numbers_free)
    quiet = free and space.tracks_body  # only a space about the body: health data
    hidden = figure_ids(items, tracks_body=True) if quiet else frozenset()
    outlook = progress(space, items, ctx, numbers_hidden=free)
    blocks = render_space(space, items, ctx)
    if quiet:
        blocks = hide_blocks(blocks, hidden, redacting=True)
        items = list(censor(items, hidden, redacting=True))
        space = replace(space, title=redact(space.title))
    return SpaceView(
        space=space,
        items=tuple(items),
        blocks=blocks,
        today=today,
        goal_text=goal_text(space, today),
        plans=plan_pays(items, ctx),
        pace=outlook.pace,
        finish=outlook.finish,
        hidden=hidden,
        numbers_hidden=quiet,
    )


def _touch(space: Space, now: datetime) -> Space:
    """The space as a change to its items leaves it: a new version, changed now."""
    return replace(space, version=space.version + 1, updated_at=now)


def _layout_json(layout: Layout | Mapping[str, Any]) -> Any:
    return layout.model_dump(mode="json") if isinstance(layout, Layout) else dict(layout)


def _valid_layout(raw: object, items: Sequence[Item], *, allow_retired: bool = False) -> Layout:
    """The layout checked against the space's own items. ``LayoutError`` is a ``ValueError``
    the channels do not know, so it becomes the refusal they do."""
    try:
        return validate_layout(raw, block_items(items), allow_retired=allow_retired)
    except LayoutError as exc:
        raise InvalidInput(str(exc)) from None


# --- the scaffold every change goes through ---------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Done:
    space: Space  # the space after the change (``is`` the old one when nothing changed)
    label: str
    changed: tuple[ItemId, ...]
    recipe: dict[str, Any] | None  # None: there is nothing to undo


_NOTHING = ""


def _undo_for(record: ChangeRecord, now: datetime) -> Undo | None:
    if record.undo is None or record.used_at is not None or now - record.created_at > UNDO_WINDOW:
        return None
    return Undo(str(record.id), record.label)


async def _replay(
    work: SpaceUnitOfWork, user: User, space_id: SpaceId, record: ChangeRecord, now: datetime
) -> Change:
    """The same request again: the same answer, with the space as it is now. Nothing changes."""
    if record.space_id != space_id:
        raise InvalidInput(_OP_REUSED)
    space = await _own_space(work, user.id, space_id)
    await _gate(work, user.id, space)
    items = await work.spaces.items(user.id, space_id)
    view = await _view(work, user, space, items, now)
    return Change(view, _undo_for(record, now), tuple(ItemId(i) for i in record.changed))


type _Core = Callable[[SpaceUnitOfWork, User, Space, list[Item]], Awaitable[_Done]]


async def _change(
    uow: UnitOfWork, user_id: UserId, space_id: SpaceId, op_id: UUID, now: datetime, core: _Core
) -> Change:
    work = _work(uow)
    async with work:
        await work.space_changes.hold_op(user_id, op_id)
        user = await _user(work, user_id)
        seen = await work.space_changes.by_op(user_id, op_id)
        if seen is not None:
            return await _replay(work, user, space_id, seen, now)
        space = await _own_space(work, user_id, space_id, lock=True)
        await _gate(work, user_id, space)
        items = await work.spaces.items(user_id, space_id)
        done = await core(work, user, space, items)
        after = done.space
        if after is not space:
            await _gate(work, user_id, after)
            await work.spaces.save(after, expected_version=space.version)
        token = uuid4()
        await work.space_changes.add(
            ChangeRecord(
                id=token,
                user_id=user_id,
                space_id=space_id,
                op_id=op_id,
                label=done.label,
                changed=tuple(done.changed),
                created_at=now,
                undo=done.recipe,
            )
        )
        await work.space_changes.prune(user_id, now - RECORD_KEPT)
        view = await _view(work, user, after, await work.spaces.items(user_id, space_id), now)
        await work.commit()
    return Change(
        view,
        Undo(str(token), done.label) if done.recipe is not None else None,
        tuple(done.changed),
    )


# --- create, open, list -----------------------------------------------------------------------


async def create_space(
    uow: UnitOfWork,
    user_id: UserId,
    space: Space,
    items: Sequence[Item],
    *,
    op_id: UUID,
    now: datetime,
) -> Change:
    """Store a new space with its items and layout, in one transaction. ``space`` and ``items``
    are a checked draft (``agent.space_draft.draft_to_space``: real ids, the layout naming them);
    they are checked again here, since they are about to be stored: the space is the user's own,
    new and active, the items fit it one after another (200 at most, a result after its
    measure), the layout fits the items, and a linked cost is a live money-out transaction of the
    user's. ``Conflict`` past 20 active spaces; ``ConsentRequired`` for a space that tracks the
    body without Health consent. The same ``op_id`` again answers with the space already made."""
    work = _work(uow)
    async with work:
        await work.space_changes.hold_op(user_id, op_id)
        user = await _user(work, user_id)
        seen = await work.space_changes.by_op(user_id, op_id)
        if seen is not None:
            return await _replay(work, user, seen.space_id, seen, now)
        if space.user_id != user_id:
            raise NotFound(_NOT_FOUND)
        if space.status is not SpaceStatus.ACTIVE or space.version != 1:
            raise InvalidInput("A new space starts active, at its first version.")
        await _gate(work, user_id, space)
        checked: list[Item] = []
        # A result needs its measure to be there first.
        for item in sorted(items, key=lambda i: i.data.kind == "result"):
            if item.space_id != space.id:
                raise InvalidInput("An item belongs to a different space.")
            checked.append(new_item(space, checked, item.data, now, id=item.id))
        # Health's weight-loss gates: a refused target is left off, the measure stays.
        checked, held = await screen_items(
            work, user_id, checked, tracks_body=space.tracks_body, now=now
        )
        space = replace(space, layout=_valid_layout(space.layout, checked))
        await work.spaces.create(space)
        stored = [await work.spaces.add_item(user_id, i) for i in checked]
        token = uuid4()
        changed = tuple(i.id for i in stored)
        label = "Undo creating the space"
        await work.space_changes.add(
            ChangeRecord(
                id=token,
                user_id=user_id,
                space_id=space.id,
                op_id=op_id,
                label=label,
                changed=changed,
                created_at=now,
                undo={"kind": "created", "version": space.version},
            )
        )
        await work.space_changes.prune(user_id, now - RECORD_KEPT)
        view = await _view(work, user, space, stored, now)
        await work.commit()
    return Change(view, Undo(str(token), label), changed, held)


async def get_space(
    uow: UnitOfWork, user_id: UserId, space_id: SpaceId, *, now: datetime
) -> SpaceView:
    """Open a space. No model call: rows, then code."""
    work = _work(uow)
    async with work:
        user = await _user(work, user_id)
        space = await _own_space(work, user_id, space_id)
        await _gate(work, user_id, space)
        return await _view(work, user, space, await work.spaces.items(user_id, space_id), now)


async def list_spaces(uow: UnitOfWork, user_id: UserId, *, now: datetime) -> list[SpaceRow]:
    """The user's spaces: active first, then archived, each most recently changed first. A space
    that tracks the body is left out without Health consent."""
    work = _work(uow)
    async with work:
        user = await _user(work, user_id)
        _, today = _today(user, now)
        spaces = await work.spaces.list_for(user_id)
        if any(s.tracks_body for s in spaces) and not await _has_consent(work, user_id):
            spaces = [s for s in spaces if not s.tracks_body]
        profile = await work.health.get_profile(user_id)
    if profile and profile.numbers_free:  # a body figure typed into a title stays off the list
        spaces = [replace(s, title=redact(s.title)) if s.tracks_body else s for s in spaces]
    spaces.sort(key=lambda s: s.status is not SpaceStatus.ACTIVE)  # stable: order kept in a group
    return [SpaceRow(s, goal_text(s, today)) for s in spaces]


# --- find a similar space ---------------------------------------------------------------------


async def find_similar(
    uow: UnitOfWork, user_id: UserId, words: str, *, limit: int = MAX_SIMILAR
) -> list[Match]:
    """The user's active spaces whose title or subject is close to ``words``: plain text
    matching on whole words, no model. The title scores the share of the shorter set of words
    that both have; the subject (the title and the labels of its measures) scores the share of
    ``words`` it covers. Half or more counts; the best score counts, the best match first. A
    space that tracks the body is left out without Health consent."""
    wanted = word_set(words)
    if not wanted:
        return []
    work = _work(uow)
    async with work:
        spaces = await work.spaces.list_for(user_id, SpaceStatus.ACTIVE)
        if any(s.tracks_body for s in spaces) and not await _has_consent(work, user_id):
            spaces = [s for s in spaces if not s.tracks_body]
        found: list[Match] = []
        for space in spaces:
            title = word_set(space.title)
            score = share(title, wanted, min(len(title), len(wanted)))
            if score < CLOSE:
                subject = set(title)
                for item in await work.spaces.items(user_id, space.id):
                    if isinstance(item.data, MeasureData):
                        subject |= word_set(item.data.label)
                score = max(score, share(frozenset(subject), wanted, len(wanted)))
            if score >= CLOSE:
                found.append(Match(space, round(score, 3)))
    found.sort(key=lambda m: (-m.score, -m.space.updated_at.timestamp()))
    return found[:limit]


# --- change a space ---------------------------------------------------------------------------


def _fields_label(before: Space, after: Space) -> str:
    keys = [k for k in EDITABLE if field_value(before, k) != field_value(after, k)]
    return f"Undo changing the {FIELD_WORD[keys[0]]}" if len(keys) == 1 else "Undo the changes"


async def change_space(
    uow: UnitOfWork,
    user_id: UserId,
    space_id: SpaceId,
    edit: SpaceEdit,
    *,
    op_id: UUID,
    version: int | None,
    now: datetime,
) -> Change:
    """Change a space's own fields. ``version`` is the one the caller opened: ``Conflict`` if
    the space has changed since (None skips the check, for Prime, which reads it fresh)."""

    async def core(work: SpaceUnitOfWork, user: User, space: Space, items: list[Item]) -> _Done:
        if version is not None and version != space.version:
            raise Conflict(_STALE)
        given: dict[str, Any] = {
            k: v
            for k, v in (
                ("title", unredact(edit.title, space.title)),
                ("look", edit.look),
                ("goal_date", edit.goal_date),
                ("budget", edit.budget),
                ("tracks_body", edit.tracks_body),
            )
            if v is not KEEP
        }
        after = edit_space(space, items, now, **given) if given else space
        if edit.layout is not KEEP:
            after = replace(after, layout=_valid_layout(_layout_json(edit.layout), items))
        if all(field_value(space, k) == field_value(after, k) for k in EDITABLE):
            return _Done(space, _NOTHING, (), None)
        final = replace(after, version=space.version + 1, updated_at=now)
        return _Done(final, _fields_label(space, final), (), field_recipe(space, final))

    return await _change(uow, user_id, space_id, op_id, now, core)


async def archive_space(
    uow: UnitOfWork, user_id: UserId, space_id: SpaceId, *, op_id: UUID, now: datetime
) -> Change:
    async def core(work: SpaceUnitOfWork, user: User, space: Space, items: list[Item]) -> _Done:
        after = archive(space, now)
        if after is space:
            return _Done(space, _NOTHING, (), None)
        recipe = {
            "kind": "fields",
            "before": {"status": space.status.value, "archived_at": None},
            "expect": {"status": after.status.value},
        }
        return _Done(after, "Undo archiving the space", (), recipe)

    return await _change(uow, user_id, space_id, op_id, now, core)


async def restore_space(
    uow: UnitOfWork, user_id: UserId, space_id: SpaceId, *, op_id: UUID, now: datetime
) -> Change:
    """Back from the archive. ``Conflict`` when the user already has 20 active spaces."""

    async def core(work: SpaceUnitOfWork, user: User, space: Space, items: list[Item]) -> _Done:
        after = unarchive(space, now, active_spaces=await work.spaces.count_active(user.id))
        if after is space:
            return _Done(space, _NOTHING, (), None)
        recipe = {
            "kind": "fields",
            "before": {
                "status": space.status.value,
                "archived_at": space.archived_at.isoformat() if space.archived_at else None,
            },
            "expect": {"status": after.status.value},
        }
        return _Done(after, "Undo restoring the space", (), recipe)

    return await _change(uow, user_id, space_id, op_id, now, core)


async def delete_space(uow: UnitOfWork, user_id: UserId, space_id: SpaceId) -> Deleted:
    """Delete a space and its items for good. Transactions it linked stay in the ledger. There
    is no Undo. Deleting never needs Health consent."""
    work = _work(uow)
    async with work:
        await _own_space(work, user_id, space_id, lock=True)
        items = await work.spaces.items(user_id, space_id)
        kept = sum(
            1 for i in items if isinstance(i.data, CostData) and i.data.transaction_id is not None
        )
        await work.spaces.delete(user_id, space_id)
        await work.commit()
    return Deleted(linked_kept=kept)


# --- change an item ---------------------------------------------------------------------------


async def add_item(
    uow: UnitOfWork,
    user_id: UserId,
    space_id: SpaceId,
    raw: Mapping[str, Any],
    *,
    op_id: UUID,
    now: datetime,
) -> Change:
    """Add an item (``raw`` has its ``kind`` and fields). A linked cost needs a live money-out
    transaction of the user's. When no block of the page shows the new item, the block for its
    kind is added in the same change, and the same Undo takes both away; when the page already
    has 8 blocks the item is still saved and nothing shows it (the caller says so)."""

    async def core(work: SpaceUnitOfWork, user: User, space: Space, items: list[Item]) -> _Done:
        item = new_item(space, items, parse_item(raw), now)
        await refuse_new_target(
            work, user.id, items, item.id, item.data, tracks_body=space.tracks_body, now=now
        )
        stored = await work.spaces.add_item(user.id, item)
        recipe: dict[str, Any] = {
            "kind": "added",
            "items": [{"id": str(stored.id), "data": data_json(stored)}],
        }
        after = _touch(space, now)
        layout = layout_showing(space.layout, [*items, stored], stored)
        if layout is not None and layout != space.layout:
            after = replace(after, layout=layout)
            recipe["layout"] = field_recipe(space, after, ["layout"])
        label = f"Undo adding the {stored.data.kind}"
        return _Done(after, label, (stored.id,), recipe)

    return await _change(uow, user_id, space_id, op_id, now, core)


async def update_item(
    uow: UnitOfWork,
    user_id: UserId,
    space_id: SpaceId,
    item_id: UUID,
    changes: Mapping[str, Any],
    *,
    op_id: UUID,
    now: datetime,
) -> Change:
    """Change fields of an item: ``changes`` is laid over what it is now (a field set to null is
    cleared). An item cannot change its kind."""

    async def core(work: SpaceUnitOfWork, user: User, space: Space, items: list[Item]) -> _Done:
        item = find(items, item_id)
        if item is None:
            raise NotFound(_NO_ITEM)
        now_held = data_json(item)
        sent = {k: unredact(v, now_held.get(k)) for k, v in changes.items()}
        data = parse_item({**now_held, **sent})
        edited = edit_item(space, items, item.id, data, now)
        if edited.data == item.data:
            return _Done(space, _NOTHING, (), None)
        await refuse_new_target(
            work, user.id, items, item.id, edited.data, tracks_body=space.tracks_body, now=now
        )
        await work.spaces.update_item(user.id, edited)
        recipe = {
            "kind": "edited",
            "id": str(item.id),
            "before": data_json(item),
            "after": data_json(edited),
        }
        label = f"Undo the change to the {item.data.kind}"
        return _Done(_touch(space, now), label, (item.id,), recipe)

    return await _change(uow, user_id, space_id, op_id, now, core)


async def remove_item(
    uow: UnitOfWork,
    user_id: UserId,
    space_id: SpaceId,
    item_id: UUID,
    *,
    op_id: UUID,
    now: datetime,
) -> Change:
    """Remove an item; a measure takes its results with it, and Undo puts them all back."""

    async def core(work: SpaceUnitOfWork, user: User, space: Space, items: list[Item]) -> _Done:
        target = find(items, item_id)
        gone = ids_removed_with(items, item_id)
        if target is None or not gone:
            raise NotFound(_NO_ITEM)
        removed = [i for i in items if i.id in gone]
        await work.spaces.remove_item(user.id, space.id, ItemId(item_id))
        recipe = {"kind": "removed", "items": [snapshot(i) for i in removed]}
        word = target.data.kind
        label = f"Undo removing the {word}" + (" and its results" if len(removed) > 1 else "")
        return _Done(_touch(space, now), label, tuple(i.id for i in removed), recipe)

    return await _change(uow, user_id, space_id, op_id, now, core)


# --- undo -------------------------------------------------------------------------------------


def _key(token: str) -> UUID:
    try:
        return UUID(token)
    except ValueError:
        raise NotFound("That Undo was not found.") from None


async def _undo_one(
    work: SpaceUnitOfWork, user_id: UserId, token: str, now: datetime
) -> Space | None:
    """Put back what the change behind ``token`` did and mark it used, inside the caller's
    transaction (which commits, or rolls all of it back). The space as it is now, or None when
    Undo removed the space itself (the change was creating it)."""
    record = await work.space_changes.get(user_id, _key(token), lock=True)
    if record is None:
        raise NotFound("That Undo was not found.")
    if record.used_at is not None:
        raise Conflict("That Undo was already used.")
    if now - record.created_at > UNDO_WINDOW:
        raise Conflict("That Undo has expired. Undo works for 24 hours.")
    if record.undo is None:
        raise Conflict("There was nothing to undo.")
    space = await _own_space(work, user_id, record.space_id, lock=True)
    await _gate(work, user_id, space)
    items = await work.spaces.items(user_id, space.id)
    recipe = record.undo
    after = space
    match recipe["kind"]:
        case "created":
            if space.version != recipe["version"]:
                raise Conflict(CANT_UNDO.format(what="the space"))
            await work.spaces.delete(user_id, space.id)
            return None
        case "fields":
            after = await restore_fields(work, user_id, space, items, recipe, now)
        case "added":
            await undo_added(work, user_id, space, items, recipe)
            after = restore_added_layout(space, items, recipe, now)
        case "edited":
            await undo_edited(work, user_id, space, items, recipe, now)
            after = _touch(space, now)
        case "removed":
            await undo_removed(work, user_id, space, items, recipe, now)
            after = _touch(space, now)
        case _:
            raise Conflict("That Undo can't be used any more.")
    await work.spaces.save(after, expected_version=space.version)
    await work.space_changes.mark_used(user_id, record.id, now)
    return after


async def undo(uow: UnitOfWork, user_id: UserId, token: str, *, now: datetime) -> SpaceView | None:
    """Put back exactly what the change behind ``token`` did, once. Someone else's or an unknown
    token reads as not found; a used or expired one, or a change made since to the very thing
    Undo would restore, is ``Conflict`` with a plain sentence, and nothing is overwritten.
    Returns the space as it is now, or None when Undo removed the space itself (the change was
    creating it)."""
    return await undo_group(uow, user_id, [token], now=now)


async def undo_tokens(
    work: SpaceUnitOfWork, user_id: UserId, tokens: Sequence[str], now: datetime
) -> Space | None:
    """The changes behind ``tokens`` put back, newest first, inside the caller's transaction
    (which commits, or rolls all of it back): the last space put back, or None when the last
    change undone was creating it. ``Conflict`` as for ``undo_group``."""
    after: Space | None = None
    try:
        for token in tokens:
            after = await _undo_one(work, user_id, token, now)
    except Conflict as exc:
        if len(tokens) > 1 and str(exc).startswith(CANT_UNDO_START):
            raise Conflict(f"{exc} {NOTHING_UNDONE}") from None
        raise
    return after


async def undo_group(
    uow: UnitOfWork, user_id: UserId, tokens: Sequence[str], *, now: datetime
) -> SpaceView | None:
    """Undo several changes, in the order given (newest first), in one transaction: all of them
    or none. When one cannot be undone, ``Conflict`` says why and ends "Nothing was undone."; no
    token is used up, so the same Undo works once the cause is put right. The result is as for
    ``undo``."""
    work = _work(uow)
    async with work:
        user = await _user(work, user_id)
        after = await undo_tokens(work, user_id, tokens, now)
        if after is None:
            await work.commit()
            return None
        view = await _view(work, user, after, await work.spaces.items(user_id, after.id), now)
        await work.commit()
        return view
