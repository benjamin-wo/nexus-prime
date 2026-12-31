"""Web API: spaces, pages of the user's own for something they are working on (ADR 0009).

Every route answers 404 unless ``SPACES_ENABLED`` is on and the signed-in user has the ``spaces``
feature (``feature_on``); with the global flag off nothing is checked beyond that, not even who
is asking. Opening a space makes no model call. Creating a space is not here: it happens from
chat, through ``application.spaces.create_space``.

JSON is snake_case, except ``blocks``, which is exactly what the page draws
(``domain.space_block_shapes.RenderedBlock``, ``web/src/spaces/types.ts``).

- ``GET /spaces``: ``{spaces}``, active first, then archived. A space that tracks the body is left
  out without Health consent.
- ``GET /spaces/{id}``: the detail, with ``pace`` (one sentence about the goal date, or null) and
  ``finish`` (null, or ``{state: "reached" | "passed", title, recap, ask, measure_id}``), both
  worked out on the server from the space's own items (``domain/space_progress.py``). 404 for
  missing or someone else's. 403 with a plain sentence for a space that tracks the body when
  Health consent is missing (so for changes too).
- Every change takes a client ``op_id`` (a UUID): the same one again answers the same, changing
  nothing. It answers ``{space, undo, changed}``; ``undo`` is ``{token, label}`` or null when
  nothing changed.
- ``PATCH /spaces/{id}`` names the ``version`` it was made against: 409 when the space has
  changed since.
- ``POST /spaces/undo`` ``{token}``: 409 with a plain sentence for a used or expired token, or
  when the thing it would restore has changed since; someone else's token is 404.
- ``DELETE /spaces/{id}``: ``{linked_kept}``, how many linked transactions stay in the ledger.
"""

from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException

from nexus.application import spaces as space_cases
from nexus.application.features import SPACES, feature_on
from nexus.channels.web.security import Auth, Authed, Runtime
from nexus.channels.web.shapes import Model, MoneyOut
from nexus.domain.blocks import Look
from nexus.domain.errors import InvalidInput, NotFound
from nexus.domain.money import Money
from nexus.domain.spaces import Item, SpaceId, item_to_json


async def _switched_on(web: Runtime) -> None:
    if not web.settings.spaces_enabled:
        raise HTTPException(status_code=404)


router = APIRouter(prefix="/api", dependencies=[Depends(_switched_on)])


async def _own_switch(auth: Auth, web: Runtime) -> Authed:
    if not await feature_on(web.uow(), web.settings.spaces_enabled, auth.user.id, SPACES):
        raise HTTPException(status_code=404)
    return auth


Spaces = Annotated[Authed, Depends(_own_switch)]


# --- shapes -----------------------------------------------------------------------------------


class SpaceSummaryOut(Model):
    id: UUID
    title: str
    look: str
    goal_date: date | None
    goal_text: str | None
    status: str
    updated_at: datetime


class SpaceItemOut(Model):
    id: UUID
    kind: str
    data: dict[str, Any]


class FinishOut(Model):
    state: Literal["reached", "passed"]
    title: str
    recap: str | None
    ask: bool  # "How did it go?" is still to be asked
    measure_id: str | None  # reached: the measure a new target is set on


class SpaceDetailOut(SpaceSummaryOut):
    version: int
    today: date  # the user's own day
    budget: MoneyOut | None
    tracks_body: bool
    blocks: list[dict[str, Any]]
    plans: dict[str, dict[str, Any]]  # each planned cost that has payments, by item id
    pace: str | None  # "will I make it?" as one finished sentence, or null: not enough to say
    finish: FinishOut | None  # the space is done (reached), or its date passed
    numbers_hidden: bool  # numbers-free: body figures are left out of blocks and items
    items: list[SpaceItemOut]


class SpaceListOut(Model):
    spaces: list[SpaceSummaryOut]


class UndoOut(Model):
    token: str
    label: str


class ChangeOut(Model):
    space: SpaceDetailOut
    undo: UndoOut | None
    changed: list[UUID]


class UndoneOut(Model):
    # Null only when Undo took the space itself away (the change was creating it).
    space: SpaceDetailOut | None


class DeletedOut(Model):
    linked_kept: int


def _summary(row: space_cases.SpaceRow) -> SpaceSummaryOut:
    s = row.space
    return SpaceSummaryOut(
        id=s.id,
        title=s.title,
        look=s.look.value,
        goal_date=s.goal_date,
        goal_text=row.goal_text,
        status=s.status.value,
        updated_at=s.updated_at,
    )


def _data(item: Item, view: space_cases.SpaceView) -> dict[str, Any]:
    """An item as the page holds it; one whose figures are hidden (numbers-free) says so and has
    null for its target or value."""
    data = item_to_json(item.data)
    if item.id in view.hidden:
        data = {**data, "hidden": True, **{k: None for k in ("value", "target") if k in data}}
    return data


def _detail(view: space_cases.SpaceView) -> SpaceDetailOut:
    s = view.space
    base = _summary(space_cases.SpaceRow(s, view.goal_text))
    return SpaceDetailOut(
        **base.model_dump(),
        version=s.version,
        today=view.today,
        budget=MoneyOut(amount=str(s.budget.amount), currency=s.budget.currency)
        if s.budget
        else None,
        tracks_body=s.tracks_body,
        blocks=[dict(b) for b in view.blocks],
        plans={k: dict(v) for k, v in view.plans.items()},
        pace=view.pace,
        finish=FinishOut(**asdict(view.finish)) if view.finish else None,
        numbers_hidden=view.numbers_hidden,
        items=[SpaceItemOut(id=i.id, kind=i.data.kind, data=_data(i, view)) for i in view.items],
    )


def _change(change: space_cases.Change) -> ChangeOut:
    return ChangeOut(
        space=_detail(change.view),
        undo=UndoOut(token=change.undo.token, label=change.undo.label) if change.undo else None,
        changed=list(change.changed),
    )


def _uuid(value: str, what: str) -> UUID:
    try:
        return UUID(value)
    except ValueError:
        raise NotFound(f"That {what} was not found.") from None


# --- requests ---------------------------------------------------------------------------------


class BudgetIn(Model):
    amount: str
    currency: str


class OpIn(Model):
    op_id: UUID  # the client's id for this request: the same one again changes nothing more


class PatchIn(OpIn):
    version: int  # the version the client opened
    title: str | None = None
    look: str | None = None
    goal_date: date | None = None
    budget: BudgetIn | None = None
    layout: dict[str, Any] | None = None


class ItemIn(OpIn):
    # Held loosely: the domain checks the shape and says which field broke which rule, without
    # repeating what was written.
    item: dict[str, Any]


class ItemPatchIn(OpIn):
    changes: dict[str, Any]


class UndoIn(Model):
    token: str


def _edit(body: PatchIn) -> space_cases.SpaceEdit:
    """Only the fields the client sent: null clears a goal date or a budget, and is refused for
    the rest."""
    sent = body.model_fields_set
    fields: dict[str, Any] = {}
    for name in ("title", "look", "layout"):
        if name in sent:
            if getattr(body, name) is None:
                raise InvalidInput(f"The {name} cannot be cleared.")
            fields[name] = getattr(body, name)
    if "look" in fields:
        try:
            fields["look"] = Look(fields["look"])
        except ValueError:
            raise InvalidInput(
                f"look must be one of: {', '.join(look.value for look in Look)}."
            ) from None
    if "goal_date" in sent:
        fields["goal_date"] = body.goal_date
    if "budget" in sent:
        fields["budget"] = _money(body.budget) if body.budget is not None else None
    return space_cases.SpaceEdit(**fields)


def _money(budget: BudgetIn) -> Money:
    try:
        return Money.of(Decimal(budget.amount.strip()), budget.currency.strip().upper())
    except (InvalidOperation, InvalidInput):
        raise InvalidInput(
            "A budget is an amount like 1200.50 and a three-letter currency like SGD."
        ) from None


# --- routes -----------------------------------------------------------------------------------


@router.get("/spaces")
async def list_spaces(auth: Spaces, web: Runtime) -> SpaceListOut:
    rows = await space_cases.list_spaces(web.uow(), auth.user.id, now=web.clock())
    return SpaceListOut(spaces=[_summary(r) for r in rows])


@router.post("/spaces/undo")
async def undo(body: UndoIn, auth: Spaces, web: Runtime) -> UndoneOut:
    view = await space_cases.undo(web.uow(), auth.user.id, body.token, now=web.clock())
    return UndoneOut(space=_detail(view) if view is not None else None)


@router.get("/spaces/{space_id}")
async def get_space(space_id: str, auth: Spaces, web: Runtime) -> SpaceDetailOut:
    view = await space_cases.get_space(
        web.uow(), auth.user.id, SpaceId(_uuid(space_id, "space")), now=web.clock()
    )
    return _detail(view)


@router.patch("/spaces/{space_id}")
async def change_space(space_id: str, body: PatchIn, auth: Spaces, web: Runtime) -> ChangeOut:
    change = await space_cases.change_space(
        web.uow(),
        auth.user.id,
        SpaceId(_uuid(space_id, "space")),
        _edit(body),
        op_id=body.op_id,
        version=body.version,
        now=web.clock(),
    )
    return _change(change)


@router.post("/spaces/{space_id}/items")
async def add_item(space_id: str, body: ItemIn, auth: Spaces, web: Runtime) -> ChangeOut:
    change = await space_cases.add_item(
        web.uow(),
        auth.user.id,
        SpaceId(_uuid(space_id, "space")),
        body.item,
        op_id=body.op_id,
        now=web.clock(),
    )
    return _change(change)


@router.patch("/spaces/{space_id}/items/{item_id}")
async def update_item(
    space_id: str, item_id: str, body: ItemPatchIn, auth: Spaces, web: Runtime
) -> ChangeOut:
    change = await space_cases.update_item(
        web.uow(),
        auth.user.id,
        SpaceId(_uuid(space_id, "space")),
        _uuid(item_id, "item"),
        body.changes,
        op_id=body.op_id,
        now=web.clock(),
    )
    return _change(change)


@router.delete("/spaces/{space_id}/items/{item_id}")
async def remove_item(
    space_id: str, item_id: str, op_id: UUID, auth: Spaces, web: Runtime
) -> ChangeOut:
    change = await space_cases.remove_item(
        web.uow(),
        auth.user.id,
        SpaceId(_uuid(space_id, "space")),
        _uuid(item_id, "item"),
        op_id=op_id,
        now=web.clock(),
    )
    return _change(change)


@router.post("/spaces/{space_id}/archive")
async def archive_space(space_id: str, body: OpIn, auth: Spaces, web: Runtime) -> ChangeOut:
    change = await space_cases.archive_space(
        web.uow(),
        auth.user.id,
        SpaceId(_uuid(space_id, "space")),
        op_id=body.op_id,
        now=web.clock(),
    )
    return _change(change)


@router.post("/spaces/{space_id}/restore")
async def restore_space(space_id: str, body: OpIn, auth: Spaces, web: Runtime) -> ChangeOut:
    change = await space_cases.restore_space(
        web.uow(),
        auth.user.id,
        SpaceId(_uuid(space_id, "space")),
        op_id=body.op_id,
        now=web.clock(),
    )
    return _change(change)


@router.delete("/spaces/{space_id}")
async def delete_space(space_id: str, auth: Spaces, web: Runtime) -> DeletedOut:
    done = await space_cases.delete_space(
        web.uow(), auth.user.id, SpaceId(_uuid(space_id, "space"))
    )
    return DeletedOut(linked_kept=done.linked_kept)
