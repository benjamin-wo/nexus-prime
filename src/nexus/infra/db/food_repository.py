"""PostgreSQL storage for food logging: the food database (shared by every user, so no user_id)
and each user's meals and items (every query filters on user_id)."""

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Row, any_, case, delete, func, literal, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.domain.ledger import UserId
from nexus.domain.nutrition import (
    Cooking,
    EntrySource,
    EstimateKind,
    Food,
    FoodItem,
    FoodSource,
    MealEntry,
    MealSlot,
    Nutrients,
    Portion,
    UserFood,
    words,
)
from nexus.infra.db.tables import (
    food_fix_undo,
    foods,
    meal_entries,
    meal_items,
    user_foods,
)

D = Decimal


def _food(row: Row[Any]) -> Food:
    return Food(
        id=row.id,
        source=FoodSource(row.source),
        name=row.name,
        aliases=tuple(row.aliases),
        per_100g=Nutrients(
            row.kcal_100g,
            row.protein_g_100g,
            row.carbs_g_100g,
            row.fat_g_100g,
            row.fibre_g_100g,
        ),
        portions=tuple(Portion(p["label"], D(str(p["grams"]))) for p in row.portions),
    )


def _food_values(food: Food) -> dict[str, Any]:
    n = food.per_100g
    return {
        "id": food.id,
        "source": food.source.value,
        "name": food.name,
        "aliases": list(food.aliases),
        "kcal_100g": n.kcal,
        "protein_g_100g": n.protein_g,
        "carbs_g_100g": n.carbs_g,
        "fat_g_100g": n.fat_g,
        "fibre_g_100g": n.fibre_g,
        "portions": [{"label": p.label, "grams": str(p.grams)} for p in food.portions],
    }


def _user_food(row: Row[Any]) -> UserFood:
    return UserFood(
        id=row.id,
        user_id=UserId(row.user_id),
        name=row.name,
        aliases=tuple(row.aliases),
        per_100g=Nutrients(row.kcal_100g, row.protein_g_100g, row.carbs_g_100g, row.fat_g_100g),
        usual_grams=row.usual_grams,
        updated_at=row.updated_at,
    )


def _item(row: Row[Any]) -> FoodItem:
    return FoodItem(
        food_id=row.food_id,
        grams=row.grams,
        label=row.portion_label,
        nutrients=Nutrients(row.kcal, row.protein_g, row.carbs_g, row.fat_g, row.fibre_g),
        kind=EstimateKind(row.estimate_kind),
        cooking=Cooking(row.cooking) if row.cooking else None,
        extra_uncertainty=row.extra_uncertainty,
        note=row.note,
        name=row.display_name,
        id=row.id,
        source_detail=row.source_detail,
    )


def _item_values(user_id: UserId, entry_id: UUID, position: int, item: FoodItem) -> dict[str, Any]:
    n = item.nutrients
    return {
        "id": item.id or uuid4(),
        "user_id": user_id,
        "entry_id": entry_id,
        "position": position,
        "food_id": item.food_id,
        "source_detail": item.source_detail,
        "grams": item.grams,
        "portion_label": item.label,
        "display_name": item.name,
        "estimate_kind": item.kind.value,
        "cooking": item.cooking.value if item.cooking else None,
        "extra_uncertainty": item.extra_uncertainty,
        "note": item.note,
        "kcal": n.kcal,
        "protein_g": n.protein_g,
        "carbs_g": n.carbs_g,
        "fat_g": n.fat_g,
        "fibre_g": n.fibre_g,
    }


def _entry(row: Row[Any], items: Sequence[FoodItem]) -> MealEntry:
    return MealEntry(
        id=row.id,
        user_id=UserId(row.user_id),
        meal=MealSlot(row.meal),
        eaten_at=row.eaten_at,
        source=EntrySource(row.source),
        note=row.note,
        items=tuple(items),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlFoodRepository:
    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection

    # --- the shared food database --------------------------------------------------------

    async def get_food(self, food_id: str) -> Food | None:
        row = (await self._connection.execute(select(foods).where(foods.c.id == food_id))).first()
        return _food(row) if row else None

    async def get_foods(self, ids: Sequence[str]) -> dict[str, Food]:
        if not ids:
            return {}
        rows = await self._connection.execute(select(foods).where(foods.c.id.in_(ids)))
        return {r.id: _food(r) for r in rows}

    async def find_foods(self, text: str, *, limit: int) -> list[Food]:
        clauses = [
            or_(
                foods.c.name.ilike(f"%{word}%"),
                func.array_to_string(foods.c.aliases, " ").ilike(f"%{word}%"),
            )
            for word in words(text)
        ]
        # Foods an everyday name points at ("egg") come first, whatever their name's length:
        # the domain ranking then puts them with the exact name matches.
        named = " ".join(words(text))
        query = (
            select(foods)
            .where(*clauses)
            .order_by(
                case((literal(named) == any_(foods.c.aliases), 0), else_=1),
                func.length(foods.c.name),
                foods.c.id,
            )
            .limit(limit)
        )
        return [_food(r) for r in (await self._connection.execute(query)).all()]

    async def upsert_foods(self, catalogue: Sequence[Food]) -> int:
        """Insert new foods and update changed ones; leave identical rows alone and never
        delete. Returns how many rows were written."""
        have = {r.id: _food(r) for r in await self._connection.execute(select(foods))}
        changed = [f for f in catalogue if have.get(f.id) != f]
        for start in range(0, len(changed), 2000):  # stay under the driver's parameter limit
            insert = pg_insert(foods)
            await self._connection.execute(
                insert.on_conflict_do_update(
                    index_elements=[foods.c.id],
                    set_={c.name: insert.excluded[c.name] for c in foods.c if c.name != "id"},
                ),
                [_food_values(f) for f in changed[start : start + 2000]],
            )
        return len(changed)

    # --- one user's meals ----------------------------------------------------------------

    async def add_meal(self, entry: MealEntry) -> None:
        await self._connection.execute(
            meal_entries.insert().values(
                id=entry.id,
                user_id=entry.user_id,
                meal=entry.meal.value,
                eaten_at=entry.eaten_at,
                source=entry.source.value,
                note=entry.note,
                created_at=entry.created_at,
                updated_at=entry.updated_at,
            )
        )
        await self._add_items(entry)

    async def _add_items(self, entry: MealEntry) -> None:
        if entry.items:
            await self._connection.execute(
                meal_items.insert(),
                [
                    _item_values(entry.user_id, entry.id, i, item)
                    for i, item in enumerate(entry.items)
                ],
            )

    async def replace_meal(self, entry: MealEntry) -> bool:
        result = await self._connection.execute(
            update(meal_entries)
            .where(meal_entries.c.id == entry.id, meal_entries.c.user_id == entry.user_id)
            .values(
                meal=entry.meal.value,
                eaten_at=entry.eaten_at,
                source=entry.source.value,
                note=entry.note,
                updated_at=entry.updated_at,
            )
        )
        if not result.rowcount:
            return False
        await self._connection.execute(
            delete(meal_items).where(
                meal_items.c.entry_id == entry.id, meal_items.c.user_id == entry.user_id
            )
        )
        await self._add_items(entry)
        return True

    async def delete_meal(self, user_id: UserId, meal_id: UUID) -> bool:
        await self._connection.execute(
            delete(meal_items).where(
                meal_items.c.entry_id == meal_id, meal_items.c.user_id == user_id
            )
        )
        result = await self._connection.execute(
            delete(meal_entries).where(
                meal_entries.c.id == meal_id, meal_entries.c.user_id == user_id
            )
        )
        return bool(result.rowcount)

    async def _with_items(self, user_id: UserId, rows: Sequence[Row[Any]]) -> list[MealEntry]:
        if not rows:
            return []
        found = await self._connection.execute(
            select(meal_items)
            .where(meal_items.c.user_id == user_id, meal_items.c.entry_id.in_([r.id for r in rows]))
            .order_by(meal_items.c.entry_id, meal_items.c.position)
        )
        by_entry: dict[UUID, list[FoodItem]] = {}
        for item in found:
            by_entry.setdefault(item.entry_id, []).append(_item(item))
        return [_entry(r, by_entry.get(r.id, [])) for r in rows]

    async def get_meal(self, user_id: UserId, meal_id: UUID) -> MealEntry | None:
        row = (
            await self._connection.execute(
                select(meal_entries).where(
                    meal_entries.c.id == meal_id, meal_entries.c.user_id == user_id
                )
            )
        ).first()
        return (await self._with_items(user_id, [row]))[0] if row else None

    async def latest_meal_since(self, user_id: UserId, since: datetime) -> MealEntry | None:
        row = (
            await self._connection.execute(
                select(meal_entries)
                .where(meal_entries.c.user_id == user_id, meal_entries.c.created_at >= since)
                .order_by(meal_entries.c.created_at.desc(), meal_entries.c.id)
                .limit(1)
            )
        ).first()
        return (await self._with_items(user_id, [row]))[0] if row else None

    async def list_meals(
        self, user_id: UserId, *, start: datetime, end: datetime, limit: int
    ) -> list[MealEntry]:
        rows = (
            await self._connection.execute(
                select(meal_entries)
                .where(
                    meal_entries.c.user_id == user_id,
                    meal_entries.c.eaten_at >= start,
                    meal_entries.c.eaten_at < end,
                )
                .order_by(meal_entries.c.eaten_at, meal_entries.c.id)
                .limit(limit)
            )
        ).all()
        return await self._with_items(user_id, rows)

    # --- one user's own dishes -----------------------------------------------------------

    async def find_user_food(self, user_id: UserId, key: str) -> UserFood | None:
        """The user's dish whose name is ``key`` or has it as an alias (both already
        ``dish_key``s)."""
        row = (
            await self._connection.execute(
                select(user_foods)
                .where(
                    user_foods.c.user_id == user_id,
                    or_(user_foods.c.name == key, literal(key) == any_(user_foods.c.aliases)),
                )
                .order_by(case((user_foods.c.name == key, 0), else_=1), user_foods.c.name)
                .limit(1)
            )
        ).first()
        return _user_food(row) if row else None

    async def get_user_food(self, user_id: UserId, dish_id: UUID) -> UserFood | None:
        row = (
            await self._connection.execute(
                select(user_foods).where(
                    user_foods.c.user_id == user_id, user_foods.c.id == dish_id
                )
            )
        ).first()
        return _user_food(row) if row else None

    async def list_user_foods(self, user_id: UserId) -> list[UserFood]:
        rows = await self._connection.execute(
            select(user_foods).where(user_foods.c.user_id == user_id).order_by(user_foods.c.name)
        )
        return [_user_food(r) for r in rows]

    async def save_user_food(self, dish: UserFood) -> None:
        """Insert the dish, or replace the one with the same name (one per name per user)."""
        n = dish.per_100g
        values = {
            "aliases": list(dish.aliases),
            "kcal_100g": n.kcal,
            "protein_g_100g": n.protein_g,
            "carbs_g_100g": n.carbs_g,
            "fat_g_100g": n.fat_g,
            "usual_grams": dish.usual_grams,
            "updated_at": dish.updated_at,
        }
        insert = pg_insert(user_foods).values(
            id=dish.id,
            user_id=dish.user_id,
            name=dish.name,
            created_at=dish.updated_at,
            **values,
        )
        await self._connection.execute(
            insert.on_conflict_do_update(index_elements=["user_id", "name"], set_=values)
        )

    async def delete_user_food(self, user_id: UserId, dish_id: UUID) -> bool:
        result = await self._connection.execute(
            delete(user_foods).where(user_foods.c.user_id == user_id, user_foods.c.id == dish_id)
        )
        return bool(result.rowcount)

    async def delete_user_food_named(self, user_id: UserId, key: str) -> None:
        await self._connection.execute(
            delete(user_foods).where(user_foods.c.user_id == user_id, user_foods.c.name == key)
        )

    # --- Undo for a correction -----------------------------------------------------------

    async def add_food_fix_undo(
        self,
        user_id: UserId,
        token: str,
        snapshot: dict[str, Any],
        at: datetime,
        *,
        since: datetime,
    ) -> None:
        # Rows past their time are of no use: clear the user's own as one is added.
        await self._connection.execute(
            delete(food_fix_undo).where(
                food_fix_undo.c.user_id == user_id, food_fix_undo.c.created_at < since
            )
        )
        await self._connection.execute(
            food_fix_undo.insert().values(
                token=token, user_id=user_id, snapshot=snapshot, created_at=at
            )
        )

    async def take_food_fix_undo(
        self, user_id: UserId, token: str, *, since: datetime
    ) -> dict[str, Any] | None:
        row = (
            await self._connection.execute(
                delete(food_fix_undo)
                .where(
                    food_fix_undo.c.user_id == user_id,
                    food_fix_undo.c.token == token,
                    food_fix_undo.c.created_at >= since,
                )
                .returning(food_fix_undo.c.snapshot)
            )
        ).first()
        return None if row is None else dict(row.snapshot)
