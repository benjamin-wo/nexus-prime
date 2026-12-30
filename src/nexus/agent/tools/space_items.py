"""``update_space_items``: add, change and remove the items a space owns (ADR 0009, plan step 3.6).

A result logged, a task ticked, someone's reply set, a cost or note added, a target changed. A
clear single change applies at once, with its Undo; removing a measure that has results, or
changing several items in one call, asks the user first through the usual confirm card. Code
parses what the model sent (a time as ``24:10``, a status as a word), the use cases in
``application.spaces`` check it and keep the Undo, and the reply carries the finished figures of
the blocks the change touched.
"""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import Field

from nexus.agent.tools import space_common as common
from nexus.agent.tools.core import Args, ToolContext, ToolResult
from nexus.agent.tools.space_text import blocks_text, label, q
from nexus.application import spaces as space_cases
from nexus.domain.errors import InvalidInput, NexusError
from nexus.domain.spaces import (
    CostData,
    Item,
    MeasureData,
    PersonStatus,
    ResultData,
    SpaceId,
    UnitKind,
    space_currency,
    stated_currency,
)

MAX_CHANGES = 20
_WHAT = ("measure", "result", "task", "person", "cost", "note")


class ItemChange(Args):
    action: Literal["add", "change", "remove"]
    kind: Literal["measure", "result", "task", "person", "cost", "note"] | None = Field(
        None, description="add: what is being added"
    )
    item: str | None = Field(
        None, description="change, remove: the item's id from read_space (or its exact title)"
    )
    measure: str | None = Field(None, description="result: the measure's id or exact title")
    value: str | None = Field(
        None,
        description="result: what was recorded, as the user said it ('24:10' for a time, '30')",
    )
    on: date | None = Field(None, description="result: the day, ISO; leave out for today")
    title: str | None = Field(
        None, description="measure, task or cost: its title (a new one, when changing)"
    )
    name: str | None = Field(None, description="person: their name")
    text: str | None = Field(None, description="note: the note")
    status: Literal["in", "maybe", "out", "waiting"] | None = Field(
        None, description="person: their reply: in, maybe, out, or waiting (not answered)"
    )
    note: str | None = Field(None, description="person: a short note about them")
    amount: str | None = Field(None, description="cost: the planned amount, as text ('1200')")
    currency: str | None = Field(
        None,
        description=(
            "cost, amount measure: the currency code the user stated ('USD' for '300 USD', "
            "'EUR' for €); leave out when they gave none or a bare $. Never convert"
        ),
    )
    transaction_id: str | None = Field(
        None,
        description=(
            "cost: link to a ledger transaction (the id log_expense or find_transactions gave) "
            "instead of an amount, for money spent on what the space is about"
        ),
    )
    due: date | None = Field(None, description="task: the date, ISO")
    clear_due: bool = Field(False, description="task: remove its date")
    done: bool | None = Field(None, description="task: ticked (true) or not (false)")
    target: str | None = Field(
        None, description="measure: the goal the user stated ('23:00' for a time, '24')"
    )
    clear_target: bool = Field(False, description="measure: remove its goal")
    unit: Literal["distance_time", "count", "amount", "number"] | None = Field(
        None,
        description="add measure: a time over a distance, a whole-number count, money, or a number",
    )
    distance_km: str | None = Field(None, description="add measure, distance_time: km")
    adds_up: bool | None = Field(
        None, description="add measure, count or amount: do results add up to a running total"
    )
    unit_label: str | None = Field(
        None, description="add measure, number: 'kg'; 'seconds' for a time"
    )


class ItemsArgs(Args):
    space: str | None = Field(
        None, description="The space's id or title; leave out to use the one open in the app"
    )
    changes: list[ItemChange] = Field(min_length=1, max_length=MAX_CHANGES)


# --- reading what the model sent ------------------------------------------------------------------


def _decimal(text: str | None, what: str) -> Decimal:
    try:
        return Decimal((text or "").strip().replace(",", ""))
    except InvalidOperation:
        raise InvalidInput(f"{what} is not a number: write it as text, like '12.5'.") from None


def _seconds(text: str) -> Decimal:
    """``24:10`` or ``1:02:03`` or plain seconds, as seconds."""
    parts = text.strip().split(":")
    if len(parts) > 3 or not all(parts):
        raise InvalidInput("a time is minutes and seconds, like 24:10, or hours too, 1:02:03.")
    total = Decimal(0)
    for part in parts:
        total = total * 60 + _decimal(part, "a time")
    return total


def _figure(measure: MeasureData | None, text: str | None, unit: str | None, what: str) -> Decimal:
    typed = ":" in (text or "") and unit == UnitKind.NUMBER.value  # a new time, no distance
    clock = measure.is_time if measure else unit == UnitKind.DISTANCE_TIME.value or typed
    return _seconds(text or "") if clock else _decimal(text, what)


def _linked(text: str) -> dict[str, Any]:
    try:
        return {"linked": True, "transaction_id": UUID(text.strip())}
    except ValueError:
        raise InvalidInput(
            "transaction_id is not an id from log_expense or find_transactions."
        ) from None


def _currency(c: ItemChange, view: space_cases.SpaceView, ctx: ToolContext) -> str:
    """What a new cost or amount is in: the currency the user stated, else the space's own, else
    theirs. Never the space's own for a number stated in another (the domain then refuses it)."""
    own = space_currency(view.space, view.items)
    return stated_currency(c.currency) or own or ctx.user.home_currency


def _in_its_currency(c: ItemChange, own: str | None) -> None:
    """A figure for something already in a currency (an amount measure, a planned cost) is in
    that one: a figure stated in another is refused, never saved as if it were."""
    stated = stated_currency(c.currency)
    if stated and own and stated != own:
        raise InvalidInput(
            f"That is in {own}, not {stated}. Nothing is converted: ask for the amount in {own}."
        )


def _raw_add(c: ItemChange, view: space_cases.SpaceView, ctx: ToolContext) -> dict[str, Any]:
    items = view.items
    if c.kind is None:
        raise InvalidInput(f"add needs a kind: {', '.join(_WHAT)}.")
    match c.kind:
        case "measure":
            if not c.title or not c.unit:
                raise InvalidInput("a new measure needs a title and a unit.")
            raw: dict[str, Any] = {"kind": "measure", "label": c.title, "unit": c.unit}
            if c.target:
                raw["target"] = _figure(None, c.target, c.unit, "the target")
            if c.unit == "distance_time":
                if not c.distance_km:
                    raise InvalidInput("a time over a distance needs distance_km.")
                raw["distance_m"] = int(_decimal(c.distance_km, "the distance") * 1000)
            if c.unit in ("count", "amount"):
                raw["adds_up"] = c.adds_up
            if c.unit == "amount":
                raw["currency"] = _currency(c, view, ctx)
            if c.unit == "number" and c.unit_label:
                raw["unit_label"] = c.unit_label
            if c.unit == "number" and ":" in (c.target or ""):
                raw["unit_label"] = "seconds"  # what the target was just read as
            return raw
        case "result":
            if not c.measure or c.value is None:
                raise InvalidInput("a result needs its measure and a value.")
            measure = common.by_ref(items, c.measure, kinds=("measure",))
            if not isinstance(measure.data, MeasureData):
                raise InvalidInput("a result belongs to a measure.")
            _in_its_currency(c, measure.data.currency)
            return {
                "kind": "result",
                "measure_id": str(measure.id),
                "value": _figure(measure.data, c.value, None, "the value"),
                "on": c.on or ctx.today(),
            }
        case "task":
            if not c.title:
                raise InvalidInput("a task needs a title.")
            return {"kind": "task", "title": c.title, "due": c.due, "done": bool(c.done)}
        case "person":
            if not c.name:
                raise InvalidInput("a person needs a name.")
            raw = {"kind": "person", "name": c.name, "status": c.status or PersonStatus.WAITING}
            return raw | ({"note": c.note} if c.note else {})
        case "cost":
            # Models often put what was bought under another field: any of them names the cost.
            title = c.title or c.name or c.item or c.text or c.note
            if not title:
                raise InvalidInput("a cost needs what it is for, in title.")
            if c.transaction_id:
                return {"kind": "cost", "label": title} | _linked(c.transaction_id)
            if not c.amount:
                raise InvalidInput("a cost needs an amount, or a transaction_id to link.")
            return {
                "kind": "cost",
                "label": title,
                "amount": _decimal(c.amount, "the amount"),
                "currency": _currency(c, view, ctx),
            }
        case _:
            if not c.text:
                raise InvalidInput("a note needs its text.")
            return {"kind": "note", "text": c.text}


def _changes(c: ItemChange, item: Item, items: list[Item]) -> dict[str, Any]:
    """The fields of ``item`` to change, as the use case lays them over what is saved."""
    d = item.data
    out: dict[str, Any] = {}
    if isinstance(d, ResultData):
        if c.value is not None:
            measure = next((i for i in items if i.id == d.measure_id), None)
            if measure is None or not isinstance(measure.data, MeasureData):
                raise InvalidInput("that result's measure was not found.")
            _in_its_currency(c, measure.data.currency)
            out["value"] = _figure(measure.data, c.value, None, "the value")
        if c.on:
            out["on"] = c.on
    elif isinstance(d, MeasureData):
        if c.title:
            out["label"] = c.title
        if c.target:
            out["target"] = _figure(d, c.target, None, "the target")
        if c.clear_target:
            out["target"] = None
        if c.unit_label is not None:
            out["unit_label"] = c.unit_label
    elif d.kind == "task":
        if c.title:
            out["title"] = c.title
        if c.due:
            out["due"] = c.due
        if c.clear_due:
            out["due"] = None
        if c.done is not None:
            out["done"] = c.done
    elif d.kind == "person":
        for key, said in (("name", c.name), ("status", c.status), ("note", c.note)):
            if said:
                out[key] = said
    elif isinstance(d, CostData):
        if c.title:
            out["label"] = c.title
        if c.transaction_id:  # it was paid: the ledger's amount takes the planned one's place
            out |= _linked(c.transaction_id) | {"amount": None, "currency": None}
        elif c.amount:
            if d.linked:
                raise InvalidInput("a linked cost's amount is the ledger's: change it there.")
            _in_its_currency(c, d.currency)
            out["amount"] = _decimal(c.amount, "the amount")
    elif c.text:
        out["text"] = c.text
    if not out:
        raise InvalidInput(f"nothing to change on the {d.kind}: say which fields.")
    return out


# --- asking first ---------------------------------------------------------------------------------


def _results_of(items: list[Item], measure: Item) -> int:
    return sum(
        1 for i in items if isinstance(i.data, ResultData) and i.data.measure_id == measure.id
    )


def needs_asking(c_list: list[ItemChange], items: list[Item]) -> bool:
    """Several changes at once, or removing a measure that has results."""
    if len(c_list) > 1:
        return True
    only = c_list[0]
    if only.action != "remove" or not only.item:
        return False
    try:
        target = common.by_ref(items, only.item)
    except InvalidInput:
        return False  # the call will say so
    return isinstance(target.data, MeasureData) and _results_of(items, target) > 0


def _describe(c: ItemChange, items: list[Item]) -> str:
    if c.action == "add":
        what = c.title or c.name or c.text or c.value or ""
        return f"add a {c.kind or 'item'} {q(what, 40)}".replace(' ""', "")
    target = common.by_ref(items, c.item or "")
    name = (
        f"{target.data.kind} {q(label(target), 40)}" if target.data.kind != "result" else "a result"
    )
    if c.action == "remove":
        n = _results_of(items, target) if isinstance(target.data, MeasureData) else 0
        return f"remove the {name}" + (f" and its {n} result{'s' if n != 1 else ''}" if n else "")
    return f"change the {name}"


async def confirm(ctx: ToolContext, a: ItemsArgs) -> str:
    """The card for a call that asks first; empty (nothing to confirm) for a clear single
    change. Never refuses a call: if it can't be shown it is left to fail in the run."""
    if not await common.allowed(ctx):
        return ""
    try:
        view = await common.find_space(ctx, a.space)
        items = list(view.items)
        if not needs_asking(a.changes, items):
            return ""
        lines = [f"- {_describe(c, items)}" for c in a.changes]
    except NexusError:
        return ""
    return f"Change the space {q(view.space.title, 40)}?\n" + "\n".join(lines)


# --- doing it -------------------------------------------------------------------------------------


async def _apply(ctx: ToolContext, space_id: UUID, c: ItemChange) -> tuple[space_cases.Change, str]:
    """One change through the use case, as its own request (so its own Undo)."""
    sid = SpaceId(space_id)
    view = await space_cases.get_space(ctx.uow(), ctx.user.id, sid, now=ctx.now)
    items = list(view.items)
    op = uuid4()
    uow, user = ctx.uow(), ctx.user.id
    match c.action:
        case "add":
            change = await space_cases.add_item(
                uow, user, sid, _raw_add(c, view, ctx), op_id=op, now=ctx.now
            )
            return change, f"added a {c.kind}"
        case "change":
            item = common.by_ref(items, c.item or "")
            change = await space_cases.update_item(
                uow, user, sid, item.id, _changes(c, item, items), op_id=op, now=ctx.now
            )
            return change, f"changed the {item.data.kind}"
        case _:
            item = common.by_ref(items, c.item or "")
            change = await space_cases.remove_item(uow, user, sid, item.id, op_id=op, now=ctx.now)
            return change, f"removed the {item.data.kind}"


def _unseen(changes: list[ItemChange]) -> str:
    """What to do when no block of the page shows what changed: saved, but the user would look
    at the page and see nothing."""
    if any(c.action == "add" and c.kind == "cost" for c in changes):
        return (
            "(It is saved, but no block of the page shows costs. Call update_space now to add "
            "one, so the user sees it: op add, block layers, heading Costs, no items.)"
        )
    return "(no block shows it)"


async def run(ctx: ToolContext, a: ItemsArgs) -> ToolResult:
    if not await common.allowed(ctx):
        return common.off()
    view = await common.find_space(ctx, a.space)
    space = view.space
    done: list[str] = []
    tokens: list[str] = []
    touched: set[str] = set()
    after = view
    problem: str | None = None
    for n, c in enumerate(a.changes, start=1):
        try:
            change, what = await _apply(ctx, space.id, c)
        except NexusError as exc:
            problem = f"Change {n} was refused and nothing after it was tried: {exc}"
            break
        after = change.view
        touched |= {str(i) for i in change.changed}
        if change.undo is None:
            done.append(f"{what} (nothing was different)")
            continue
        done.append(what)
        tokens.append(change.undo.token)
    if not tokens and problem:
        raise InvalidInput(problem)
    lines = [f"In {q(space.title, 40)}: " + "; ".join(done) + "." if done else "Nothing changed."]
    if problem:
        lines.append(problem)
    if touched:
        lines.append("Where it stands now (finished figures: quote them as they are):")
        lines.append(blocks_text(after, touching=frozenset(touched)) or _unseen(a.changes))
    link = common.link_text(ctx, space.id)
    if link:
        lines.append(f"Link: {link}")
    key = tokens[0] if len(tokens) == 1 else _group(space.id, tokens, ctx)
    return ToolResult(
        "\n".join(lines),
        wrote=bool(tokens),
        buttons=common.buttons(ctx, space.id, *([key] if tokens else [])),
        own_undo=True,
    )


def _group(space_id: UUID, tokens: list[str], ctx: ToolContext) -> str:
    return common.SHELF.group(ctx.user.id, common.Group(SpaceId(space_id), tuple(tokens), ctx.now))
