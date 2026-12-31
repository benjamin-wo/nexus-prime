"""Undo for spaces: the recipe each change leaves behind, and how it is put back (ADR 0009).

A recipe is JSON kept under a single-use token (``space_changes``). Each says what to put back
and what must still be as the change left it; if the very thing changed again since, Undo refuses
with a plain sentence rather than overwrite. Recipes:

- ``fields``: ``before`` (what to put back) and ``expect`` (what must still be there) for a
  space's own fields: title, look, goal date, budget, body tracking, layout, status.
- ``added``: the items the change added, as they were; Undo removes them if unchanged. When the
  change also added the block that shows them, ``layout`` holds that ``fields`` recipe and Undo
  puts the page back too, unless the page was changed again since (it then keeps the later
  layout; a block over items that are gone is simply not drawn).
- ``edited``: an item's data before and after.
- ``removed``: the items that went (a measure and its results), with their ids, positions and
  times; Undo puts them back under the same ids, so a layout that named them shows them again.
- ``created``: the space was made by the change; Undo deletes it if nothing changed since.

Nothing here puts a user's words in a sentence: the refusals name the kind of thing only.
"""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from nexus.application.space_body import restoring
from nexus.application.space_ports import SpaceUnitOfWork
from nexus.domain.blocks import Look
from nexus.domain.errors import Conflict, InvalidInput
from nexus.domain.ledger import UserId
from nexus.domain.money import Money
from nexus.domain.spaces import (
    Item,
    ItemId,
    Space,
    SpaceStatus,
    archive,
    edit_item,
    edit_space,
    ids_removed_with,
    item_to_json,
    new_item,
    parse_item,
    unarchive,
    with_layout,
)

CANT_UNDO_START = "That can't be undone now:"
CANT_UNDO = f"{CANT_UNDO_START} {{what}} changed since. Change it back by hand if you want it back."
NO_LONGER_FITS = f"{CANT_UNDO_START} what it would put back no longer fits the space."
NOTHING_UNDONE = "Nothing was undone."  # said after a group that could not be undone
FIELD_WORD = {
    "title": "title",
    "look": "look",
    "goal_date": "goal date",
    "budget": "budget",
    "tracks_body": "body tracking",
    "layout": "page layout",
}


def decimal_text(value: Decimal) -> str:
    return format(value.normalize(), "f")


def data_json(item: Item) -> dict[str, Any]:
    return item_to_json(item.data)


def find(items: Sequence[Item], item_id: UUID) -> Item | None:
    return next((i for i in items if i.id == item_id), None)


def field_value(space: Space, key: str) -> Any:
    """A field of a space as JSON, for comparing and keeping."""
    value = getattr(space, key)
    match key:
        case "look" | "status":
            return value.value
        case "goal_date" | "archived_at":
            return value.isoformat() if value is not None else None
        case "budget":
            if value is None:
                return None
            return {"amount": decimal_text(value.amount), "currency": value.currency}
        case "layout":
            return value.model_dump(mode="json")
        case _:
            return value


EDITABLE = ("title", "look", "goal_date", "budget", "tracks_body", "layout")


def field_recipe(before: Space, after: Space, keys: Sequence[str] | None = None) -> dict[str, Any]:
    """Undo for a change to a space's fields: what was there, and what must still be there
    for Undo to put it back."""
    keys = [k for k in (keys or EDITABLE) if field_value(before, k) != field_value(after, k)]
    return {
        "kind": "fields",
        "before": {k: field_value(before, k) for k in keys},
        "expect": {k: field_value(after, k) for k in keys},
    }


def from_json(key: str, value: Any) -> Any:
    match key:
        case "look":
            return Look(value)
        case "goal_date":
            return date.fromisoformat(value) if value is not None else None
        case "budget":
            return Money.of(value["amount"], value["currency"]) if value is not None else None
        case _:
            return value


WHAT = {"status": "its status", "archived_at": "its status", **FIELD_WORD}


def unchanged_since(space: Space, expect: Mapping[str, Any]) -> None:
    for key, value in expect.items():
        if field_value(space, key) != value:
            raise Conflict(CANT_UNDO.format(what=WHAT.get(key, "it")))


async def restore_fields(
    work: SpaceUnitOfWork,
    user_id: UserId,
    space: Space,
    items: Sequence[Item],
    recipe: Mapping[str, Any],
    now: datetime,
) -> Space:
    unchanged_since(space, recipe["expect"])
    before: Mapping[str, Any] = recipe["before"]
    s = space
    plain = {k: from_json(k, v) for k, v in before.items() if k in EDITABLE and k != "layout"}
    if plain:
        s = edit_space(s, items, now, **plain)
    if "layout" in before:
        s = with_layout(s, before["layout"], items, now, allow_retired=True)
    if "status" in before:
        if before["status"] == SpaceStatus.ARCHIVED.value:
            s = archive(s, now)
            if before.get("archived_at"):
                s = replace(s, archived_at=datetime.fromisoformat(before["archived_at"]))
        else:
            s = unarchive(s, now, active_spaces=await work.spaces.count_active(user_id))
    return replace(s, version=space.version + 1, updated_at=now)


# --- the recipes for items --------------------------------------------------------------------


def snapshot(item: Item) -> dict[str, Any]:
    return {
        "id": str(item.id),
        "position": item.position,
        "data": data_json(item),
        "created_at": item.created_at.isoformat(),
    }


async def undo_added(
    work: SpaceUnitOfWork,
    user_id: UserId,
    space: Space,
    items: Sequence[Item],
    recipe: Mapping[str, Any],
) -> None:
    ids = [UUID(s["id"]) for s in recipe["items"]]
    for snap in recipe["items"]:
        item = find(items, UUID(snap["id"]))
        if item is None:
            raise Conflict(CANT_UNDO.format(what="it"))
        if data_json(item) != snap["data"]:
            raise Conflict(CANT_UNDO.format(what=f"the {snap['data']['kind']}"))
    for item_id in ids:
        if not ids_removed_with(items, item_id) <= set(ids):
            raise Conflict(CANT_UNDO.format(what="its results"))
    for item_id in ids:
        await work.spaces.remove_item(user_id, space.id, ItemId(item_id))


def restore_added_layout(
    space: Space, items: Sequence[Item], recipe: Mapping[str, Any], now: datetime
) -> Space:
    """The space after Undo of an ``added`` change, one version on: with the page as it was
    before when the change also added a block and the page is still as it left it. ``items``
    are those before Undo."""
    layout = recipe.get("layout")
    if layout is not None and all(field_value(space, k) == v for k, v in layout["expect"].items()):
        gone = {UUID(s["id"]) for s in recipe["items"]}
        kept = [i for i in items if i.id not in gone]
        return with_layout(space, layout["before"]["layout"], kept, now, allow_retired=True)
    return replace(space, version=space.version + 1, updated_at=now)


async def undo_edited(
    work: SpaceUnitOfWork,
    user_id: UserId,
    space: Space,
    items: Sequence[Item],
    recipe: Mapping[str, Any],
    now: datetime,
) -> None:
    item = find(items, UUID(recipe["id"]))
    if item is None:
        raise Conflict(CANT_UNDO.format(what="it"))
    if data_json(item) != recipe["after"]:
        raise Conflict(CANT_UNDO.format(what=f"the {recipe['after']['kind']}"))
    try:
        before = parse_item(recipe["before"])
        # What is put back may not bring in a target Health's gates would refuse now.
        before = (await restoring(
            work, user_id, items, [(item.id, before)], tracks_body=space.tracks_body, now=now
        )).get(item.id, before)  # fmt: skip
        restored = edit_item(space, items, item.id, before, now)
        await work.spaces.update_item(user_id, restored)
    except (InvalidInput, Conflict):
        raise Conflict(NO_LONGER_FITS) from None


async def undo_removed(
    work: SpaceUnitOfWork,
    user_id: UserId,
    space: Space,
    items: Sequence[Item],
    recipe: Mapping[str, Any],
    now: datetime,
) -> None:
    have = list(items)
    snaps = sorted(recipe["items"], key=lambda s: (s["data"]["kind"] == "result", s["position"]))
    try:
        back = [(ItemId(UUID(s["id"])), parse_item(s["data"])) for s in snaps]
        kept = await restoring(work, user_id, items, back, tracks_body=space.tracks_body, now=now)
        for snap in snaps:
            if find(have, UUID(snap["id"])) is not None:
                raise Conflict(NO_LONGER_FITS)
            ident = ItemId(UUID(snap["id"]))
            data = kept.get(ident) or parse_item(snap["data"])
            item = new_item(space, have, data, now, id=ident, restoring=True)
            born = datetime.fromisoformat(snap["created_at"])
            item = replace(item, created_at=born, position=snap["position"])
            have.append(await work.spaces.add_item(user_id, item, put_back=True))
    except (InvalidInput, Conflict):
        raise Conflict(NO_LONGER_FITS) from None
