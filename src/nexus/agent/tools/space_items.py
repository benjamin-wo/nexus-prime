"""``update_space_items``: add, change and remove the items a space owns (ADR 0009, plan step 3.6).

A result logged, a task ticked, someone's reply set, a cost or note added, a target changed. A
clear single change applies at once, with its Undo; removing a measure that has results, or
changing several items in one call, asks the user first through the usual confirm card. Code
parses what the model sent (a time as ``24:10``, a status as a word), the use cases in
``application.spaces`` check it and keep the Undo, and the reply carries the finished figures of
the blocks the change touched.
"""

from collections.abc import Sequence
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal
from uuid import UUID, uuid4

from pydantic import Field

from nexus.agent.tools import space_common as common
from nexus.agent.tools.core import Args, ToolContext, ToolResult
from nexus.agent.tools.space_text import (
    FIGURE_HIDDEN,
    NUMBERS_FREE,
    blocks_text,
    label,
    q,
    short,
    value_text,
)
from nexus.application import spaces as space_cases
from nexus.domain.errors import InvalidInput, NexusError
from nexus.domain.money import Money
from nexus.domain.space_blocks import day_text
from nexus.domain.space_body import hidden_ids
from nexus.domain.spaces import (
    CostData,
    Item,
    MeasureData,
    PersonStatus,
    ResultData,
    SpaceId,
    UnitKind,
    parse_item,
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
        None,
        description=(
            "measure, task or cost: its words, always in title (not name, item or text); "
            "a new one, when changing"
        ),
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
    pays: str | None = Field(
        None,
        description=(
            "cost with transaction_id: the planned cost (its id, or exact title) this payment is "
            "towards. The plan keeps its amount; the payment is its own cost"
        ),
    )
    settled: bool | None = Field(
        None,
        description=(
            "cost: true when the planned cost is paid in full. On an add with pays: this payment "
            "settles its plan. On a change of the planned cost: mark it paid in full (true) or "
            "open again (false)"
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
        description=(
            "add measure: a time over a distance, a whole-number count (never hours or a score), "
            "money, or a number. change measure: only count to number, so it can hold fractions"
        ),
    )
    distance_km: str | None = Field(None, description="add measure, distance_time: km")
    adds_up: bool | None = Field(
        None, description="add measure, count or amount: do results add up to a running total"
    )
    unit_label: str | None = Field(
        None,
        description="add measure, or a count made a number: 'kg', 'hours'; 'seconds' for a time",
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


# Where a model puts an item's own words when it does not use the field that is meant for them:
# when adding, and when changing (where ``item`` names the item, and ``note`` or ``text`` may be a
# person's note, so they are never taken as a new name).
_OTHER_WORDS = {
    "measure": ("name", "item", "text", "measure", "value"),
    "task": ("name", "item", "text", "value", "note"),
    "cost": ("name", "item", "text", "note"),
    "person": ("title", "item", "text", "value"),
    "note": ("title", "name", "item", "value", "note"),
}
_OTHER_WORDS_WHEN_CHANGING = {
    "measure": ("name", "text"),
    "task": ("name", "text"),
    "cost": ("name", "text"),
    "person": ("title",),
    "note": ("title", "name"),
}
_OWN = {"measure": "title", "task": "title", "cost": "title", "person": "name", "note": "text"}


def _words(c: ItemChange, kind: str, *, adding: bool = True) -> str | None:
    """An item's own words (a title, a name, a note's text): from the field meant for them, else
    from the one other field that holds words. Two others that differ are refused, never guessed
    between; a figure in ``value`` is no words."""
    own = _OWN[kind]
    if said := (getattr(c, own) or "").strip():
        return said
    given: dict[str, str] = {}
    for field in (_OTHER_WORDS if adding else _OTHER_WORDS_WHEN_CHANGING)[kind]:
        text = (getattr(c, field) or "").strip()
        if text and (field != "value" or any(map(str.isalpha, text))):
            given[field] = text
    if len({t.casefold() for t in given.values()}) > 1:
        sent = ", ".join(f"{f} {q(t, 30)}" for f, t in given.items())
        raise InvalidInput(
            f"I can't tell which of these is the {kind}'s words ({sent}). "
            f"Send them in `{own}` and not in the others."
        )
    return next(iter(given.values()), None)


def _result_value(d: MeasureData, ref: str, text: str | None, what: str) -> Decimal:
    """The figure for a result of the measure ``d`` (``ref`` is its short id). A fraction for a
    count (5.5 hours) is refused with what to send instead, never rounded and never worked round
    by removing the measure."""
    value = _figure(d, text, None, what)
    if d.unit is UnitKind.COUNT and value != value.to_integral():
        name, shown = q(d.label, 40), f"{value.normalize():f}"
        if d.adds_up:
            how = (
                f"{name} counts whole things that add up, so {shown} does not fit. Ask the user "
                "for a whole number, or add a new `number` measure for the fractions."
            )
        else:
            how = (
                f"{name} is a count of whole things and {shown} is not whole. If it can have a "
                "fraction (hours, a score), change the measure to a plain number first: "
                f"change item {ref} with `unit` number and a `unit_label` like "
                "'hours' (its results and target stay, and Undo works), then add the result "
                "again; both can be in one call. If it is whole things, ask the user for a "
                "whole number."
            )
        raise InvalidInput(
            f"A count is a whole number: {how} Never remove the measure to start again: its "
            "results go with it."
        )
    return value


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


PAYS_NEEDS_LINK = (
    "pays and settled go with a payment: log the expense first, then add the cost with its "
    "transaction_id."
)
PAY_INSTEAD = (
    "a planned cost keeps its amount: add the payment as its own cost instead (action add, kind "
    "cost, title, transaction_id, pays this item's id), and settled true if it pays it in full."
)


def _plan_of(c: ItemChange, items: Sequence[Item]) -> Item | None:
    """The planned cost a payment is towards, named by its id or exact title; None when it pays
    towards nothing."""
    if not c.pays:
        return None
    plan = common.by_ref(items, c.pays, kinds=("cost",))
    if not isinstance(plan.data, CostData) or plan.data.linked:
        raise InvalidInput("pays names a payment: name the planned cost it is towards.")
    return plan


def _raw_add(c: ItemChange, view: space_cases.SpaceView, ctx: ToolContext) -> dict[str, Any]:
    items = view.items
    if c.kind is None:
        raise InvalidInput(f"add needs a kind: {', '.join(_WHAT)}.")
    match c.kind:
        case "measure":
            title = _words(c, "measure")
            if not title:
                raise InvalidInput(
                    "a new measure needs its name in `title` (like 'Mock test') and a `unit`."
                )
            if not c.unit:
                raise InvalidInput(
                    "a new measure needs a `unit`: distance_time (a time over a distance, with "
                    "distance_km), count (whole things, with adds_up), amount (money) or number "
                    "(anything else, such as hours or a score, with unit_label like 'hours')."
                )
            raw: dict[str, Any] = {"kind": "measure", "label": title, "unit": c.unit}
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
            ref = c.measure or c.item or c.title or c.name
            if not ref or c.value is None:
                raise InvalidInput(
                    "a result needs its `measure` (the measure's id or exact title) and a `value`."
                )
            measure = common.by_ref(items, ref, kinds=("measure",))
            if not isinstance(measure.data, MeasureData):
                raise InvalidInput("a result belongs to a measure.")
            _in_its_currency(c, measure.data.currency)
            return {
                "kind": "result",
                "measure_id": str(measure.id),
                "value": _result_value(measure.data, short(measure), c.value, "the value"),
                "on": c.on or ctx.today(),
            }
        case "task":
            if not (title := _words(c, "task")):
                raise InvalidInput("a task needs its words in `title` (what to do).")
            return {"kind": "task", "title": title, "due": c.due, "done": bool(c.done)}
        case "person":
            if not (name := _words(c, "person")):
                raise InvalidInput("a person needs their `name`.")
            raw = {"kind": "person", "name": name, "status": c.status or PersonStatus.WAITING}
            return raw | ({"note": c.note} if c.note else {})
        case "cost":
            plan = _plan_of(c, items)
            if not (title := _words(c, "cost") or (label(plan) if plan else "")):
                raise InvalidInput("a cost needs what it is for, in `title`.")
            if c.transaction_id:
                raw = {"kind": "cost", "label": title} | _linked(c.transaction_id)
                return raw | ({"pays": str(plan.id)} if plan else {})
            if c.pays or c.settled is not None:
                raise InvalidInput(PAYS_NEEDS_LINK)
            if not c.amount:
                raise InvalidInput("a cost needs an `amount`, or a `transaction_id` to link.")
            return {
                "kind": "cost",
                "label": title,
                "amount": _decimal(c.amount, "the amount"),
                "currency": _currency(c, view, ctx),
            }
        case _:
            if not (text := _words(c, "note")):
                raise InvalidInput("a note needs its `text`.")
            return {"kind": "note", "text": text}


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
            out["value"] = _result_value(measure.data, short(measure), c.value, "the value")
        if c.on:
            out["on"] = c.on
    elif isinstance(d, MeasureData):
        if title := _words(c, "measure", adding=False):
            out["label"] = title
        if c.target:
            out["target"] = _figure(d, c.target, None, "the target")
        if c.clear_target:
            out["target"] = None
        if c.unit and c.unit != d.unit.value:
            if not (d.unit is UnitKind.COUNT and c.unit == "number"):
                raise InvalidInput(
                    "a measure's unit can't be changed, except a count to a plain number (`unit` "
                    "number, with a `unit_label` like 'hours'). Otherwise add a new measure and "
                    "leave this one: never remove it, its results go with it."
                )
            out |= {"unit": "number", "adds_up": None, "unit_label": c.unit_label}
        elif c.unit_label is not None:
            if d.unit is not UnitKind.NUMBER:
                raise InvalidInput(
                    f"a {d.unit.value} has no unit label. To make it a plain number that can "
                    "hold fractions (hours, a score), send `unit` number with the `unit_label`."
                )
            out["unit_label"] = c.unit_label
    elif d.kind == "task":
        if title := _words(c, "task", adding=False):
            out["title"] = title
        if c.due:
            out["due"] = c.due
        if c.clear_due:
            out["due"] = None
        if c.done is not None:
            out["done"] = c.done
    elif d.kind == "person":
        for key, said in (
            ("name", _words(c, "person", adding=False)),
            ("status", c.status),
            ("note", c.note),
        ):
            if said:
                out[key] = said
    elif isinstance(d, CostData):
        if title := _words(c, "cost", adding=False):
            out["label"] = title
        if c.transaction_id:
            if not d.linked:
                raise InvalidInput(PAY_INSTEAD)
            out |= _linked(c.transaction_id)
        elif c.amount:
            if d.linked:
                raise InvalidInput("a linked cost's amount is the ledger's: change it there.")
            _in_its_currency(c, d.currency)
            out["amount"] = _decimal(c.amount, "the amount")
        if c.settled is not None:
            if d.linked:
                raise InvalidInput("only a planned cost is paid in full: a payment is not.")
            out["settled"] = c.settled
    elif text := _words(c, "note", adding=False):
        out["text"] = text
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


def _shown(
    f: dict[str, Any], measure: MeasureData | None, today: date, adding: bool, quiet: bool = False
) -> list[str]:
    """The values a change saves, as the page words them: a reply, a note, an amount in its
    currency, a figure and its day, a date, ticked or not, a goal."""
    parts: list[str] = []
    if "status" in f:
        parts.append(PersonStatus(f["status"]).value)
    if "note" in f:
        parts.append(f"note {q(f['note'], 40)}")
    if f.get("linked"):
        parts.append("paid, the amount is the ledger's")
    elif f.get("amount") is not None:
        parts.append(str(Money(f["amount"], f["currency"])))
    if f.get("settled") is not None:
        parts.append("paid in full" if f["settled"] else "not paid in full")
    when = day_text(f["on"], today) if "on" in f else None
    if "value" in f and measure is not None:
        figure = FIGURE_HIDDEN if quiet else value_text(measure, f["value"])
        parts.append(figure + (f" on {when}" if when else ""))
    elif when:
        parts.append(when)
    if "due" in f and (f["due"] or not adding):
        parts.append("due " + (day_text(f["due"], today) if f["due"] else "no date"))
    if "done" in f and (f["done"] or not adding):
        parts.append("done" if f["done"] else "not done")
    if "target" in f and measure is not None:
        goal = f"target {FIGURE_HIDDEN if quiet else value_text(measure, f['target'])}"
        goal = "no target" if f["target"] is None else goal
        parts.append(goal)
    return parts


def _measure_of(data: Any, items: list[Item]) -> Item | None:
    """The measure that a measure is, or that a result belongs to."""
    if isinstance(data, MeasureData):
        return next((i for i in items if i.data is data), None)
    if isinstance(data, ResultData):
        return next((i for i in items if i.id == data.measure_id), None)
    return None


def _is_body(owner: Item | None, measure: MeasureData | None, view: space_cases.SpaceView) -> bool:
    """Whether a change is to a figure of the body or of what is eaten (numbers-free hides it):
    an item the page hides, or a measure that is about to be one."""
    if owner is not None and owner.id in view.hidden:
        return True
    return measure is not None and bool(
        hidden_ids([(uuid4(), measure)], tracks_body=view.space.tracks_body)
    )


def _describe(c: ItemChange, view: space_cases.SpaceView, ctx: ToolContext) -> str:
    items, today = list(view.items), ctx.today()
    if c.action == "add":
        try:
            what = (_words(c, c.kind) if c.kind in _OWN else None) or c.value or ""
        except InvalidInput:
            what = ""  # the call will say which words it could not tell apart
        text = f"add a {c.kind or 'item'} {q(what, 40)}".replace(' ""', "")
        try:
            raw = _raw_add(c, view, ctx)
            data = parse_item(raw)
        except InvalidInput:
            return text  # the call will say what is wrong
        measure = data if isinstance(data, MeasureData) else None
        if isinstance(data, ResultData):
            of = _measure_of(data, items)
            measure = of.data if of and isinstance(of.data, MeasureData) else None
            text = f"add a result of {q(label(of), 40)}" if of else text
        owner = _measure_of(data, items)
        quiet = view.numbers_hidden and _is_body(owner, measure, view)
        shown = _shown(raw, measure, today, adding=True, quiet=quiet)
        return text + (": " + ", ".join(shown) if shown else "")
    target = common.by_ref(items, c.item or "")
    name = (
        f"{target.data.kind} {q(label(target), 40)}" if target.data.kind != "result" else "a result"
    )
    if c.action == "remove":
        n = _results_of(items, target) if isinstance(target.data, MeasureData) else 0
        gone = f" and delete its {n} result{'s' if n != 1 else ''} with it" if n else ""
        return f"remove the {name}{gone}"
    text = f"change the {name}"
    try:
        out = _changes(c, target, items)
    except InvalidInput:
        return text
    of = _measure_of(target.data, items)
    measure = of.data if of and isinstance(of.data, MeasureData) else None
    if isinstance(target.data, CostData):
        out = {"currency": target.data.currency, **out}
    quiet = view.numbers_hidden and _is_body(of, measure, view)
    shown = _shown(out, measure, today, adding=False, quiet=quiet)
    shown += [f"now {q(out[k], 40)}" for k in ("label", "title", "name", "text") if k in out]
    return text + (": " + ", ".join(shown) if shown else "")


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
        lines = [f"- {_describe(c, view, ctx)}" for c in a.changes]
    except NexusError:
        return ""
    return f"Change the space {q(view.space.title, 40)}?\n" + "\n".join(lines)


# --- doing it -------------------------------------------------------------------------------------


async def _apply(
    ctx: ToolContext, space_id: UUID, c: ItemChange
) -> list[tuple[space_cases.Change, str]]:
    """One change through the use case, as its own request (so its own Undo). A payment that
    settles its plan is two: the payment, then the plan paid in full."""
    sid = SpaceId(space_id)
    view = await space_cases.get_space(ctx.uow(), ctx.user.id, sid, now=ctx.now)
    items = list(view.items)
    op = uuid4()
    uow, user = ctx.uow(), ctx.user.id
    match c.action:
        case "add":
            raw = _raw_add(c, view, ctx)
            change = await space_cases.add_item(uow, user, sid, raw, op_id=op, now=ctx.now)
            done = [(change, f"added a {c.kind}")]
            if c.settled and raw.get("pays"):
                try:
                    done.append(await _settle(ctx, sid, UUID(raw["pays"])))
                except NexusError as exc:  # the payment stands, with its Undo
                    done = [(change, f"added a cost (the plan could not be marked paid: {exc})")]
            return done
        case "change":
            item = common.by_ref(items, c.item or "")
            change = await space_cases.update_item(
                uow, user, sid, item.id, _changes(c, item, items), op_id=op, now=ctx.now
            )
            return [(change, f"changed the {item.data.kind}")]
        case _:
            item = common.by_ref(items, c.item or "")
            change = await space_cases.remove_item(uow, user, sid, item.id, op_id=op, now=ctx.now)
            return [(change, f"removed the {item.data.kind}")]


async def _settle(ctx: ToolContext, sid: SpaceId, plan: UUID) -> tuple[space_cases.Change, str]:
    """The planned cost marked paid in full, after a payment that settles it."""
    change = await space_cases.update_item(
        ctx.uow(), ctx.user.id, sid, plan, {"settled": True}, op_id=uuid4(), now=ctx.now
    )
    return change, "marked the planned cost paid in full"


def _unseen(count: int) -> str:
    """What to say when the item just added is saved but no block shows it: adding the block for
    it was tried first, so the page is full (``update_space`` would be refused too)."""
    what = "an item you added" if count == 1 else f"{count} items you added"
    return (
        f"(Saved, but nothing on the page shows {what}: the page already has as many blocks as "
        "it can hold. Tell the user so plainly. They would need to remove or change a block "
        "before it shows; do not say it is on the page.)"
    )


async def run(ctx: ToolContext, a: ItemsArgs) -> ToolResult:
    if not await common.allowed(ctx):
        return common.off()
    view = await common.find_space(ctx, a.space)
    space = view.space
    done: list[str] = []
    tokens: list[str] = []
    touched: set[str] = set()
    added: list[str] = []
    after = view
    problems: list[str] = []
    for n, c in enumerate(a.changes, start=1):
        try:
            made = await _apply(ctx, space.id, c)
        except NexusError as exc:
            # The others are independent: each is still tried, and the ones refused are named.
            problems.append(f"Change {n} was refused and was not saved: {exc}")
            continue
        for step, (change, what) in enumerate(made):
            after = change.view
            touched |= {str(i) for i in change.changed}
            if c.action == "add" and step == 0:
                added += [str(i) for i in change.changed]
            if change.undo is None:
                done.append(f"{what} (nothing was different)")
                continue
            done.append(what)
            tokens.append(change.undo.token)
    if not tokens and problems:
        raise InvalidInput("\n".join(problems))
    lines = [f"In {q(space.title, 40)}: " + "; ".join(done) + "." if done else "Nothing changed."]
    said = lines[0]  # the user's part, if the turn is cut short; the rest is for the model
    if problems:
        n = len(problems)
        said += f"\n{n} other change{'s were' if n > 1 else ' was'} not saved."
        lines += problems
        lines.append(
            "Say plainly which of the user's changes were not saved and why. Send each of those "
            "again with the fix, or ask the user, and don't say it is saved until it is."
        )
    if touched:
        lines.append("Where it stands now (finished figures: quote them as they are):")
        on_page = {i for b in after.blocks for i in b["itemIds"]}
        hidden = [i for i in added if i not in on_page]
        text = blocks_text(after, touching=frozenset(touched))
        if text or not hidden:
            lines.append(text or "(no block shows it)")
        if hidden:
            lines.append(_unseen(len(hidden)))
    if after.numbers_hidden:
        lines.append(NUMBERS_FREE)
    if tokens and _sends_nothing(a.changes):
        lines.append(TASKS_SEND_NOTHING)
    link = common.link_text(ctx, space.id)
    if link:
        lines.append(f"Link: {link}")
    key = tokens[0] if len(tokens) == 1 else _group(space.id, tokens, ctx)
    return ToolResult(
        "\n".join(lines),
        wrote=bool(tokens),
        buttons=common.buttons(ctx, space.id, *([key] if tokens else [])),
        own_undo=True,
        said=said,
    )


TASKS_SEND_NOTHING = (
    "(A task on a space's page sends no reminder or message to anyone: it only shows on the page. "
    "It is not a reminder, so never call it one. If the user asked to be reminded, say plainly "
    "that the page will not remind them; what does remind is a bill: load the bills skill and "
    "add_bill a one-off, due on the date, which goes out 7, 3 and 1 days before it, by the day "
    "and never at a time. Offer that only if they asked to be reminded.)"
)


def _sends_nothing(changes: list[ItemChange]) -> bool:
    """Whether a call added or dated a task: the model is then told what a task does not do."""
    return any(c.due or c.kind == "task" for c in changes if c.action != "remove")


def _group(space_id: UUID, tokens: list[str], ctx: ToolContext) -> str:
    return common.SHELF.group(ctx.user.id, common.Group(SpaceId(space_id), tuple(tokens), ctx.now))
