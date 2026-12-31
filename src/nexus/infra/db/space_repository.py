"""Spaces and their items (``spaces``, ``space_items``) on one connection (ADR 0009).

The domain rules that need no database are ``nexus.domain.spaces``; what only the database can
settle is here, under a lock so two requests cannot both pass a limit: 20 active spaces per
user (a per-user advisory lock), 200 items per space and the next position (the space row,
locked), a result's measure and a cost's transaction (looked at, with the foreign keys and the
unique index behind them for anything that gets past). Row-level security shows each user only
their own rows, so another user's space reads as absent.
"""

from collections.abc import Collection
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, func, insert, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection

from nexus.application.space_ports import SpaceRepository
from nexus.domain.blocks import Layout, Look
from nexus.domain.errors import Conflict, InvalidInput, NotFound
from nexus.domain.ledger import UserId
from nexus.domain.money import Money
from nexus.domain.spaces import (
    MAX_ITEMS,
    CostData,
    Item,
    ItemId,
    ResultData,
    Space,
    SpaceId,
    SpaceStatus,
    check_can_create,
    item_to_json,
    parse_item,
)
from nexus.infra.db.space_tables import space_items, spaces
from nexus.infra.db.tables import transactions

_KEPT_IN_COLUMNS = {"kind", "measure_id", "transaction_id"}
_STALE = "This space changed since you opened it. Reload it and try again."


def _space(row: Any) -> Space:
    budget = (
        Money(row.budget_amount, row.budget_currency) if row.budget_amount is not None else None
    )
    return Space(
        id=SpaceId(row.id),
        user_id=UserId(row.user_id),
        title=row.title,
        look=Look(row.look),
        goal_date=row.goal_date,
        budget=budget,
        status=SpaceStatus(row.status),
        tracks_body=row.tracks_body,
        layout=Layout.model_validate(row.layout),
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
        archived_at=row.archived_at,
    )


def _item(row: Any) -> Item:
    raw: dict[str, Any] = {**row.data, "kind": row.kind}
    if row.measure_id is not None:
        raw["measure_id"] = row.measure_id
    if row.transaction_id is not None:
        raw["transaction_id"] = row.transaction_id
    return Item(
        id=ItemId(row.id),
        space_id=SpaceId(row.space_id),
        position=row.position,
        data=parse_item(raw),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _columns(item: Item) -> dict[str, Any]:
    """The item as row values. The fields that are columns (a result's measure, a cost's
    transaction) are not repeated in ``data``."""
    data = item_to_json(item.data)
    return {
        "kind": item.data.kind,
        "data": {k: v for k, v in data.items() if k not in _KEPT_IN_COLUMNS},
        "measure_id": item.data.measure_id if isinstance(item.data, ResultData) else None,
        "transaction_id": item.data.transaction_id if isinstance(item.data, CostData) else None,
        "updated_at": item.updated_at,
    }


class SqlSpaceRepository(SpaceRepository):
    def __init__(self, connection: AsyncConnection) -> None:
        self._c = connection

    # --- spaces ---------------------------------------------------------------------------

    async def _one_at_a_time(self, user_id: UserId) -> None:
        """Hold this user's spaces still until the transaction ends, so two requests cannot
        both pass the limit. Independent of any row, so it works before the first exists."""
        await self._c.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"spaces:{user_id}"},
        )

    async def _active_besides(self, user_id: UserId, space_id: SpaceId | None) -> int:
        s = spaces.c
        stmt = select(func.count()).where(
            s.user_id == user_id, s.status == SpaceStatus.ACTIVE.value
        )
        if space_id is not None:
            stmt = stmt.where(s.id != space_id)
        return int((await self._c.execute(stmt)).scalar_one())

    async def count_active(self, user_id: UserId) -> int:
        return await self._active_besides(user_id, None)

    async def create(self, space: Space) -> None:
        if space.status is SpaceStatus.ACTIVE:
            await self._one_at_a_time(space.user_id)
            check_can_create(await self.count_active(space.user_id))
        await self._c.execute(
            insert(spaces).values(
                id=space.id,
                user_id=space.user_id,
                title=space.title,
                look=space.look.value,
                goal_date=space.goal_date,
                budget_amount=space.budget.amount if space.budget else None,
                budget_currency=space.budget.currency if space.budget else None,
                status=space.status.value,
                tracks_body=space.tracks_body,
                layout=space.layout.model_dump(mode="json"),
                version=space.version,
                created_at=space.created_at,
                updated_at=space.updated_at,
                archived_at=space.archived_at,
            )
        )

    async def get(self, user_id: UserId, space_id: SpaceId, *, lock: bool = False) -> Space | None:
        stmt = select(spaces).where(spaces.c.id == space_id, spaces.c.user_id == user_id)
        row = (await self._c.execute(stmt.with_for_update() if lock else stmt)).first()
        return _space(row) if row else None

    async def list_for(self, user_id: UserId, status: SpaceStatus | None = None) -> list[Space]:
        s = spaces.c
        stmt = select(spaces).where(s.user_id == user_id)
        if status is not None:
            stmt = stmt.where(s.status == status.value)
        stmt = stmt.order_by(s.updated_at.desc(), s.created_at.desc(), s.id)
        return [_space(r) for r in (await self._c.execute(stmt)).all()]

    async def save(self, space: Space, *, expected_version: int) -> None:
        if space.version != expected_version + 1:
            raise ValueError("a saved change is exactly one version after the one it was made from")
        if space.status is SpaceStatus.ACTIVE:
            await self._one_at_a_time(space.user_id)
            check_can_create(await self._active_besides(space.user_id, space.id))
        s = spaces.c
        changed = await self._c.execute(
            update(spaces)
            .where(s.id == space.id, s.user_id == space.user_id, s.version == expected_version)
            .values(
                title=space.title,
                look=space.look.value,
                goal_date=space.goal_date,
                budget_amount=space.budget.amount if space.budget else None,
                budget_currency=space.budget.currency if space.budget else None,
                status=space.status.value,
                tracks_body=space.tracks_body,
                layout=space.layout.model_dump(mode="json"),
                version=space.version,
                updated_at=space.updated_at,
                archived_at=space.archived_at,
            )
            .returning(s.id)
        )
        if changed.first() is None:
            if await self.get(space.user_id, space.id) is None:
                raise NotFound("That space was not found.")
            raise Conflict(_STALE)

    async def delete(self, user_id: UserId, space_id: SpaceId) -> bool:
        s = spaces.c
        gone = await self._c.execute(
            delete(spaces).where(s.id == space_id, s.user_id == user_id).returning(s.id)
        )
        return gone.first() is not None

    # --- items ----------------------------------------------------------------------------

    async def items(self, user_id: UserId, space_id: SpaceId) -> list[Item]:
        i = space_items.c
        stmt = (
            select(space_items)
            .where(i.user_id == user_id, i.space_id == space_id)
            .order_by(i.position, i.created_at, i.id)
        )
        return [_item(r) for r in (await self._c.execute(stmt)).all()]

    async def _hold_space(self, user_id: UserId, space_id: SpaceId) -> None:
        s = spaces.c
        held = await self._c.execute(
            select(s.id).where(s.id == space_id, s.user_id == user_id).with_for_update()
        )
        if held.first() is None:
            raise NotFound("That space was not found.")

    async def _check_result(self, item: Item) -> None:
        if not isinstance(item.data, ResultData):
            return
        i = space_items.c
        found = await self._c.execute(
            select(i.kind).where(
                i.id == item.data.measure_id, i.space_id == item.space_id, i.kind == "measure"
            )
        )
        if found.first() is None:
            raise InvalidInput(
                "A result belongs to a measure of this space; that measure was not found."
            )

    async def _check_link(self, user_id: UserId, item: Item) -> None:
        """A linked cost points at the user's own money out that is still in the ledger, and
        at most once in the space. The foreign key and the unique index hold behind this."""
        data = item.data
        if not isinstance(data, CostData) or data.transaction_id is None:
            return
        t = transactions.c
        row = (
            await self._c.execute(
                select(t.direction, t.deleted_at).where(
                    t.id == data.transaction_id, t.user_id == user_id
                )
            )
        ).first()
        if row is None:
            raise InvalidInput("That transaction was not found.")
        if row.deleted_at is not None:
            raise InvalidInput("That transaction was deleted.")
        if row.direction != "out":
            raise InvalidInput("Only money you spent can be linked to a cost.")
        i = space_items.c
        taken = await self._c.execute(
            select(i.id).where(
                i.space_id == item.space_id,
                i.transaction_id == data.transaction_id,
                i.id != item.id,
            )
        )
        if taken.first() is not None:
            raise Conflict("That transaction is already linked to a cost in this space.")

    async def add_item(self, user_id: UserId, item: Item, *, put_back: bool = False) -> Item:
        await self._hold_space(user_id, item.space_id)
        i = space_items.c
        count, last = (
            await self._c.execute(
                select(func.count(), func.max(i.position)).where(i.space_id == item.space_id)
            )
        ).one()
        if count >= MAX_ITEMS:
            raise Conflict(f"A space holds {MAX_ITEMS} items. Remove some to add more.")
        await self._check_result(item)
        await self._check_link(user_id, item)
        end = 0 if last is None else last + 1
        stored = item if put_back else replace(item, position=end)
        await self._c.execute(
            insert(space_items).values(
                id=stored.id,
                user_id=user_id,
                space_id=stored.space_id,
                position=stored.position,
                created_at=stored.created_at,
                **_columns(stored),
            )
        )
        return stored

    async def update_item(self, user_id: UserId, item: Item) -> None:
        await self._hold_space(user_id, item.space_id)
        await self._check_result(item)
        await self._check_link(user_id, item)
        i = space_items.c
        changed = await self._c.execute(
            update(space_items)
            .where(i.id == item.id, i.user_id == user_id, i.space_id == item.space_id)
            .values(**_columns(item))
            .returning(i.id)
        )
        if changed.first() is None:
            raise NotFound("That item was not found.")

    async def remove_item(self, user_id: UserId, space_id: SpaceId, item_id: ItemId) -> set[ItemId]:
        i = space_items.c
        gone = await self._c.execute(
            delete(space_items)
            .where(
                i.user_id == user_id,
                i.space_id == space_id,
                (i.id == item_id) | (i.measure_id == item_id),
            )
            .returning(i.id)
        )
        return {ItemId(r.id) for r in gone}

    # --- the ledger -----------------------------------------------------------------------

    async def linked_amounts(
        self, user_id: UserId, transaction_ids: Collection[UUID]
    ) -> dict[UUID, Money]:
        if not transaction_ids:
            return {}
        t = transactions.c
        rows = await self._c.execute(
            select(t.id, t.amount, t.currency).where(
                t.user_id == user_id, t.id.in_(list(transaction_ids)), t.deleted_at.is_(None)
            )
        )
        return {r.id: Money(r.amount, r.currency) for r in rows}

    async def linked_times(
        self, user_id: UserId, transaction_ids: Collection[UUID]
    ) -> dict[UUID, datetime]:
        if not transaction_ids:
            return {}
        t = transactions.c
        rows = await self._c.execute(
            select(t.id, t.occurred_at).where(
                t.user_id == user_id, t.id.in_(list(transaction_ids)), t.deleted_at.is_(None)
            )
        )
        return {r.id: r.occurred_at for r in rows}
