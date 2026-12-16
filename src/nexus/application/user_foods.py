"""The user's own dishes: figures they corrected, remembered for next time.

A dish is what a food is made of (kcal and macros per 100 g) plus the weight the user usually
has. It is never a figure per meal, because the portion differs every time they eat it: the next
meal of the dish takes this composition and scales it by that meal's weight
(``domain.nutrition.UserFood.for_grams``).

A dish is made from a correction: the Edit sheet (``nutrition.edit_meal`` with ``remember``) or
Prime from chat (``correct_item``). Prime's correction can be undone for 30 minutes
(``undo_correction``): what the item and the dish were are kept server-side in ``food_fix_undo``
under a token, the way ``profile_undo`` keeps a profile.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from nexus.application.health_consent import require_consent
from nexus.application.health_menu import note_health_write
from nexus.application.ports import UnitOfWork
from nexus.domain.errors import Conflict, InvalidInput, NotFound
from nexus.domain.ledger import UserId
from nexus.domain.nutrition import (
    AI_MAX_KCAL,
    AI_UNKNOWN_GRAMS,
    SOURCE_USER,
    Cooking,
    EstimateKind,
    FoodItem,
    MealEntry,
    Nutrients,
    UserFood,
    check_ai_estimate,
    check_per_100g,
    dish_key,
    make_estimated_item,
    per_100g_of,
    words,
)

UNDO_WINDOW = timedelta(minutes=30)

D = Decimal


# --- the dishes -----------------------------------------------------------------------------


async def find_dish(uow: UnitOfWork, user_id: UserId, name: str) -> UserFood | None:
    """The user's dish called ``name`` (by its normalised name or an alias), if they have one."""
    key = dish_key(name)
    if not key:
        return None
    async with uow:
        return await uow.food.find_user_food(user_id, key)


async def list_dishes(uow: UnitOfWork, user_id: UserId) -> list[UserFood]:
    async with uow:
        return await uow.food.list_user_foods(user_id)


async def delete_dish(uow: UnitOfWork, user_id: UserId, dish_id: UUID) -> None:
    """Forget a dish; meals already logged keep their figures. Never needs consent."""
    async with uow:
        if not await uow.food.delete_user_food(user_id, dish_id):
            raise NotFound("no such dish")
        await uow.commit()


async def restore_dish(uow: UnitOfWork, user_id: UserId, dish: UserFood) -> None:
    """Put back a dish that was just deleted (the Undo of a delete). Its figures come from the
    browser, so they are checked; a dish of that name made since the delete is kept. It writes
    health data, so it needs consent."""
    if dish.user_id != user_id:
        raise NotFound("no such dish")
    check_per_100g(dish.per_100g)
    async with uow:
        await require_consent(uow, user_id, None)
        have = await uow.food.find_user_food(user_id, dish.name)
        if have is not None and have.name == dish.name:
            raise Conflict("you already have a dish with that name")
        await uow.food.save_user_food(dish)
        await uow.commit()


async def remember(
    uow: UnitOfWork,
    user_id: UserId,
    name: str,
    nutrients: Nutrients,
    grams: Decimal,
    *,
    now: datetime,
) -> UserFood | None:
    """Inside the unit of work: keep ``nutrients`` for ``grams`` of the dish ``name`` as the
    user's own, as figures per 100 g with ``grams`` as their usual serving (replacing any dish
    of that name, aliases kept). None when there is nothing to keep: no name, or a weight that
    was only a placeholder."""
    key = dish_key(name)
    if not key or grams <= AI_UNKNOWN_GRAMS:
        return None
    have = await uow.food.find_user_food(user_id, key)
    if have is not None and have.name != key:
        have = None  # another dish that has this name as an alias: it keeps its aliases
    dish = UserFood(
        have.id if have else uuid4(),
        user_id,
        key,
        have.aliases if have else (),
        per_100g_of(nutrients, grams),
        grams,
        now,
    )
    await uow.food.save_user_food(dish)
    return dish


# --- a correction made by chat --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Corrected:
    meal: MealEntry
    item: FoodItem  # as it is now
    previous: FoodItem
    dish: UserFood | None  # the dish remembered; None for a change of portion only
    token: str  # for the Undo button


def _item_json(item: FoodItem) -> dict[str, Any]:
    n = item.nutrients
    return {
        "id": None if item.id is None else str(item.id),
        "food_id": item.food_id,
        "grams": str(item.grams),
        "label": item.label,
        "nutrients": [
            str(n.kcal),
            str(n.protein_g),
            str(n.carbs_g),
            str(n.fat_g),
            None if n.fibre_g is None else str(n.fibre_g),
        ],
        "kind": item.kind.value,
        "cooking": item.cooking.value if item.cooking else None,
        "extra_uncertainty": str(item.extra_uncertainty),
        "note": item.note,
        "name": item.name,
        "source_detail": item.source_detail,
    }


def _item_from_json(data: dict[str, Any]) -> FoodItem:
    kcal, protein, carbs, fat, fibre = data["nutrients"]
    return FoodItem(
        food_id=data["food_id"],
        grams=D(data["grams"]),
        label=data["label"],
        nutrients=Nutrients(
            D(kcal), D(protein), D(carbs), D(fat), None if fibre is None else D(fibre)
        ),
        kind=EstimateKind(data["kind"]),
        cooking=Cooking(data["cooking"]) if data["cooking"] else None,
        extra_uncertainty=D(data["extra_uncertainty"]),
        note=data["note"],
        name=data["name"],
        id=UUID(data["id"]) if data["id"] else None,
        source_detail=data["source_detail"],
    )


def _dish_json(dish: UserFood) -> dict[str, Any]:
    n = dish.per_100g
    return {
        "id": str(dish.id),
        "name": dish.name,
        "aliases": list(dish.aliases),
        "per_100g": [str(n.kcal), str(n.protein_g), str(n.carbs_g), str(n.fat_g)],
        "usual_grams": str(dish.usual_grams),
    }


def _dish_from_json(user_id: UserId, data: dict[str, Any], now: datetime) -> UserFood:
    kcal, protein, carbs, fat = data["per_100g"]
    return UserFood(
        UUID(data["id"]),
        user_id,
        data["name"],
        tuple(data["aliases"]),
        Nutrients(D(kcal), D(protein), D(carbs), D(fat)),
        D(data["usual_grams"]),
        now,
    )


def _pick_item(meal: MealEntry, names: dict[str, str], wanted: str | None) -> FoodItem:
    """The item a correction is about: the one named, else the meal's only one."""
    if wanted and wanted.strip():
        asked = set(words(wanted))
        found = [
            i
            for i in meal.items
            if asked and asked <= set(words(i.name or names.get(i.food_id or "") or ""))
        ]
        if len(found) == 1:
            return found[0]
        if found:
            raise InvalidInput(f"more than one food in that meal matches {wanted!r}: name one")
        raise InvalidInput(f"nothing in that meal is called {wanted!r}")
    if len(meal.items) == 1:
        return meal.items[0]
    listed = ", ".join(i.name or names.get(i.food_id or "") or "food" for i in meal.items)
    raise InvalidInput(f"that meal has several foods ({listed}): say which one to correct")


def corrected_figures(
    old: Nutrients,
    kcal: Decimal | None,
    protein_g: Decimal | None,
    carbs_g: Decimal | None,
    fat_g: Decimal | None,
) -> Nutrients:
    """The figures after a correction, checked. A new kcal alone rescales the item's macros to
    it; macros given replace the item's; with no kcal given, kcal follows the macros (4 per g of
    protein or carbs, 9 per g of fat)."""
    if kcal is not None and old.kcal > 0:
        old = old.scaled(kcal / old.kcal)
    protein = old.protein_g if protein_g is None else protein_g
    carbs = old.carbs_g if carbs_g is None else carbs_g
    fat = old.fat_g if fat_g is None else fat_g
    if kcal is None:
        kcal = old.kcal if protein_g is None and carbs_g is None and fat_g is None else None
    if kcal is None:
        kcal = 4 * protein + 4 * carbs + 9 * fat
    return check_ai_estimate(kcal, protein, carbs, fat)


RECENT = timedelta(days=14)


async def _names(uow: UnitOfWork, meal: MealEntry) -> dict[str, str]:
    found = await uow.food.get_foods([x.food_id for x in meal.items if x.food_id])
    return {i: f.name for i, f in found.items()}


async def _recent_meal(
    uow: UnitOfWork, user_id: UserId, item: str | None, now: datetime
) -> MealEntry:
    """The meal a correction is about when none was named: the latest one logged, or, with an
    item named, the latest one that has such an item."""
    recent = await uow.food.list_meals(
        user_id, start=now - RECENT, end=now + timedelta(days=1), limit=200
    )
    if not recent:
        raise NotFound("there's no meal logged yet")
    for meal in sorted(recent, key=lambda m: (m.created_at, str(m.id)), reverse=True):
        names = await _names(uow, meal)
        if not item or not item.strip():
            return meal
        try:
            _pick_item(meal, names, item)
        except InvalidInput:
            continue
        return meal
    raise NotFound(f"no recent meal has {item!r} in it")


async def correct_item(
    uow: UnitOfWork,
    user_id: UserId,
    *,
    meal_id: UUID | None,
    item: str | None,
    kcal: Decimal | None,
    protein_g: Decimal | None,
    carbs_g: Decimal | None,
    fat_g: Decimal | None,
    grams: Decimal | None,
    now: datetime,
) -> Corrected:
    """Change one item of a meal (the last meal logged when ``meal_id`` is None) to figures the
    user gave, or to a new weight, and remember the dish for next time. Figures change what the
    dish is made of (kept per 100 g, with this weight as the usual serving); a weight alone only
    rescales the item. The item becomes the user's own (``source_detail`` user). Needs consent."""
    if all(v is None for v in (kcal, protein_g, carbs_g, fat_g, grams)):
        raise InvalidInput("say what to change: the calories, the macros or the weight")
    token = uuid4().hex
    async with uow:
        await require_consent(uow, user_id, None)
        if meal_id:
            meal = await uow.food.get_meal(user_id, meal_id)
            if meal is None:
                raise NotFound("no such meal")
        else:
            meal = await _recent_meal(uow, user_id, item, now)
        names = await _names(uow, meal)
        old = _pick_item(meal, names, item)
        name = old.name or names.get(old.food_id or "") or ""
        new_grams = grams if grams is not None else old.grams
        figures = any(v is not None for v in (kcal, protein_g, carbs_g, fat_g))
        if figures:
            if new_grams <= AI_UNKNOWN_GRAMS:
                raise InvalidInput(
                    "I don't know how much that portion weighed: give its weight in grams too"
                )
            # A new weight with figures: the figures are for the new weight. A first weight for
            # a portion nobody weighed says nothing new about what was in it.
            weighed = grams is not None and old.grams > AI_UNKNOWN_GRAMS
            base = old.nutrients.scaled(new_grams / old.grams) if weighed else old.nutrients
            nutrients = corrected_figures(base, kcal, protein_g, carbs_g, fat_g)
        else:
            if old.grams <= AI_UNKNOWN_GRAMS:
                raise InvalidInput(
                    "I don't know how much that portion weighed, so I can't rescale it: "
                    "give the calories as well"
                )
            nutrients = old.nutrients.scaled(new_grams / old.grams).quantized()
            if nutrients.kcal > max(AI_MAX_KCAL, old.nutrients.kcal):
                raise InvalidInput("that weight makes it too much for one food: check the grams")
        label = old.label if new_grams == old.grams else f"{new_grams.normalize():f} g"
        new = replace(
            make_estimated_item(
                nutrients,
                label,
                grams=new_grams,
                extra_uncertainty=old.extra_uncertainty,
                note=old.note,
                name=old.name or name or None,
                user=True,
            ),
            id=old.id,
        )
        before = await uow.food.find_user_food(user_id, dish_key(name)) if name else None
        if before is not None and before.name != dish_key(name):
            before = None  # found by an alias: ``remember`` makes a new dish and leaves this one
        dish = (
            await remember(uow, user_id, name, nutrients, new_grams, now=now) if figures else None
        )
        entry = MealEntry(
            meal.id,
            user_id,
            meal.meal,
            meal.eaten_at,
            meal.source,
            meal.note,
            tuple(new if i.id == old.id else i for i in meal.items),
            meal.created_at,
            now,
        )
        await uow.food.replace_meal(entry)
        await uow.food.add_food_fix_undo(
            user_id,
            token,
            {
                "meal_id": str(meal.id),
                "item": _item_json(old),
                "dish_key": dish_key(name),
                "dish": None if before is None else _dish_json(before),
                "remembered": dish is not None,
            },
            now,
            since=now - UNDO_WINDOW,
        )
        await note_health_write(uow, user_id)
        await uow.commit()
    return Corrected(entry, new, old, dish, token)


async def undo_correction(uow: UnitOfWork, user_id: UserId, token: str, *, now: datetime) -> bool:
    """Put the item and the dish back as they were before the correction this token names;
    False when the token is unknown, used, over 30 minutes old, or the meal has since changed
    so that the item is gone."""
    async with uow:
        snapshot = await uow.food.take_food_fix_undo(user_id, token, since=now - UNDO_WINDOW)
        if snapshot is None:
            return False
        meal = await uow.food.get_meal(user_id, UUID(snapshot["meal_id"]))
        previous = _item_from_json(snapshot["item"])
        if meal is None or not any(i.id == previous.id for i in meal.items):
            await uow.commit()  # the token is used up either way
            return False
        items = tuple(previous if i.id == previous.id else i for i in meal.items)
        await uow.food.replace_meal(replace(meal, items=items, updated_at=now))
        if snapshot["remembered"]:
            if snapshot["dish"] is None:
                await uow.food.delete_user_food_named(user_id, snapshot["dish_key"])
            else:
                await uow.food.save_user_food(_dish_from_json(user_id, snapshot["dish"], now))
        await uow.commit()
    return True


def is_user_item(item: FoodItem) -> bool:
    return item.source_detail == SOURCE_USER
