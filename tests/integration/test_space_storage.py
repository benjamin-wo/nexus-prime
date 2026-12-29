"""Spaces in the database (plan step 3.2): what is stored and returned, what Postgres refuses
whatever the code did (another user's rows, a result without its measure, a transaction linked
twice, a link to someone else's transaction), the limits, export and erasure. Every name and
figure here is made up."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application.transactions import (
    NewTransaction,
    TransactionChanges,
    delete_transaction,
    edit_transaction,
    log_transaction,
)
from nexus.domain.blocks import Look
from nexus.domain.errors import Conflict, InvalidInput, NotFound
from nexus.domain.ledger import Direction, UserId
from nexus.domain.money import Money
from nexus.domain.spaces import (
    MAX_ACTIVE_SPACES,
    MAX_ITEMS,
    CostData,
    Item,
    ItemId,
    NoteData,
    ResultData,
    Space,
    SpaceId,
    SpaceStatus,
    TaskData,
    archive,
    edit_item,
    edit_space,
    ids_removed_with,
    new_item,
    new_space,
    parse_item,
    unarchive,
    with_layout,
)
from nexus.infra.db.space_repository import SqlSpaceRepository
from nexus.infra.db.user_data import SqlUserData
from tests.fakes import NOW
from tests.integration.conftest import UowFactory

pytestmark = pytest.mark.integration


@asynccontextmanager
async def repo_for(engine: AsyncEngine, user: UserId | None) -> AsyncIterator[SqlSpaceRepository]:
    """One committed transaction as the app role, naming ``user`` (or nobody)."""
    async with engine.connect() as db:
        async with db.begin():
            if user is not None:
                await db.execute(
                    text("SELECT set_config('app.user_id', :id, true)"), {"id": str(user)}
                )
            yield SqlSpaceRepository(db)


def make(user: UserId, title: str = "Spring 10k", **kw: Any) -> Space:
    return new_space(user_id=user, title=title, look=Look.TRACK, now=NOW, **kw)


async def add(engine: AsyncEngine, user: UserId, space: Space, raw: dict[str, Any]) -> Item:
    async with repo_for(engine, user) as repo:
        items = await repo.items(user, space.id)
        item = new_item(space, items, parse_item(raw), NOW)
        return await repo.add_item(user, item)


async def spend(uow: UowFactory, user: UserId, amount: str, currency: str = "SGD") -> UUID:
    tx = await log_transaction(
        uow(), user, NewTransaction(Direction.OUT, Money.of(amount, currency), NOW)
    )
    return tx.id


async def stored(engine: AsyncEngine, user: UserId, space: Space) -> list[Item]:
    async with repo_for(engine, user) as repo:
        return await repo.items(user, space.id)


# --- a space ------------------------------------------------------------------------------------


async def test_a_space_is_stored_and_read_back_exactly(engine: AsyncEngine, alice: UserId) -> None:
    space = make(
        alice,
        goal_date=date(2027, 4, 11),
        budget=Money.of("500.50", "SGD"),
        tracks_body=True,
    )
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    async with repo_for(engine, alice) as repo:
        assert await repo.get(alice, space.id) == space
        assert [s.id for s in await repo.list_for(alice)] == [space.id]
        assert await repo.count_active(alice) == 1
        assert await repo.get(alice, SpaceId(uuid4())) is None


async def test_the_layout_is_stored_and_a_saved_layout_survives(
    engine: AsyncEngine, alice: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    measure = await add(
        engine,
        alice,
        space,
        {"kind": "measure", "label": "5 km", "unit": "distance_time", "distance_m": 5000},
    )
    layout = {
        "blocks": [{"block": "trend", "version": 1, "items": [str(measure.id)], "heading": "Pace"}]
    }
    changed = with_layout(space, layout, [measure], NOW)
    async with repo_for(engine, alice) as repo:
        await repo.save(changed, expected_version=1)
    async with repo_for(engine, alice) as repo:
        again = await repo.get(alice, space.id)
    assert again == changed and again.layout.blocks[0].items == (str(measure.id),)


async def test_a_change_names_the_version_it_was_made_against(
    engine: AsyncEngine, alice: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    first = edit_space(space, [], NOW, title="Autumn 10k")
    other = edit_space(space, [], NOW, look=Look.PARTY)
    async with repo_for(engine, alice) as repo:
        await repo.save(first, expected_version=1)
    async with repo_for(engine, alice) as repo:
        with pytest.raises(Conflict, match="changed"):
            await repo.save(other, expected_version=1)
        assert (await repo.get(alice, space.id)) == first  # the second change did not land
    async with repo_for(engine, alice) as repo:
        await repo.save(edit_space(first, [], NOW, look=Look.PARTY), expected_version=2)
        with pytest.raises(NotFound):
            gone = make(alice)
            await repo.save(edit_space(gone, [], NOW, title="x"), expected_version=1)


async def test_a_wrong_version_jump_is_a_bug_not_a_conflict(
    engine: AsyncEngine, alice: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
        with pytest.raises(ValueError, match="version"):
            await repo.save(space, expected_version=1)  # nothing changed: no new version


async def test_at_most_twenty_active_spaces_and_archived_ones_do_not_count(
    engine: AsyncEngine, alice: UserId, bob: UserId
) -> None:
    spaces = [make(alice, f"Space {n}") for n in range(MAX_ACTIVE_SPACES)]
    async with repo_for(engine, alice) as repo:
        for s in spaces:
            await repo.create(s)
    async with repo_for(engine, alice) as repo:
        assert await repo.count_active(alice) == MAX_ACTIVE_SPACES
        with pytest.raises(Conflict, match="20"):
            await repo.create(make(alice, "One too many"))
    async with repo_for(engine, bob) as repo:  # someone else's spaces never count
        await repo.create(make(bob, "Mine"))
    done = archive(spaces[0], NOW)
    async with repo_for(engine, alice) as repo:
        await repo.save(done, expected_version=1)
        await repo.create(make(alice, "Room again"))
        assert [s.status for s in await repo.list_for(alice, SpaceStatus.ARCHIVED)] == [
            SpaceStatus.ARCHIVED
        ]
        # Back to active is a 21st.
        with pytest.raises(Conflict, match="20"):
            await repo.save(unarchive(done, NOW, active_spaces=0), expected_version=2)


async def test_delete_removes_the_space_and_its_items_but_not_the_transaction(
    engine: AsyncEngine, uow: UowFactory, alice: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    tx = await spend(uow, alice, "40")
    await add(
        engine,
        alice,
        space,
        {"kind": "cost", "label": "Cake", "linked": True, "transaction_id": str(tx)},
    )
    await add(engine, alice, space, {"kind": "note", "text": "hello"})
    async with repo_for(engine, alice) as repo:
        assert await repo.delete(alice, space.id) is True
        assert await repo.delete(alice, space.id) is False
        assert await repo.get(alice, space.id) is None
        assert await repo.items(alice, space.id) == []
        assert (await repo.linked_amounts(alice, [tx])) == {tx: Money.of("40", "SGD")}


# --- items --------------------------------------------------------------------------------------


async def test_every_kind_of_item_is_stored_and_read_back_in_order(
    engine: AsyncEngine, uow: UowFactory, alice: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    tx = await spend(uow, alice, "40")
    measure = await add(
        engine,
        alice,
        space,
        {
            "kind": "measure",
            "label": "5 km",
            "unit": "distance_time",
            "distance_m": 5000,
            "target": "1440.5",
        },
    )
    raws: list[dict[str, Any]] = [
        {"kind": "result", "measure_id": str(measure.id), "value": "1510.25", "on": "2026-12-01"},
        {"kind": "task", "title": "Book", "due": "2027-01-05", "done": True},
        {"kind": "person", "name": "Asha", "status": "maybe", "note": "plus one"},
        {"kind": "cost", "label": "Venue", "amount": "200.5", "currency": "SGD"},
        {"kind": "cost", "label": "Cake", "linked": True, "transaction_id": str(tx)},
        {"kind": "note", "text": "line one\nline two"},
    ]
    added = [measure]
    for raw in raws:
        added.append(await add(engine, alice, space, raw))
    got = await stored(engine, alice, space)
    assert [i.id for i in got] == [i.id for i in added]
    assert [i.position for i in got] == list(range(7))
    assert [i.data for i in got] == [i.data for i in added]
    assert got[0].data == parse_item(
        {
            "kind": "measure",
            "label": "5 km",
            "unit": "distance_time",
            "distance_m": 5000,
            "target": "1440.5",
        }
    )
    result = got[1].data
    assert isinstance(result, ResultData) and result.value == Decimal("1510.25")
    assert result.measure_id == measure.id
    cost = got[5].data
    assert isinstance(cost, CostData) and cost.transaction_id == tx and cost.linked
    assert isinstance(got[6].data, NoteData) and got[6].data.text == "line one\nline two"
    assert all(i.created_at.tzinfo is not None for i in got)


async def test_an_item_can_be_changed_and_keeps_its_place(
    engine: AsyncEngine, alice: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    first = await add(engine, alice, space, {"kind": "task", "title": "Book"})
    await add(engine, alice, space, {"kind": "task", "title": "Pack"})
    ticked = edit_item(
        space, [first], first.id, parse_item({"kind": "task", "title": "Book", "done": True}), NOW
    )
    async with repo_for(engine, alice) as repo:
        await repo.update_item(alice, ticked)
        with pytest.raises(NotFound):
            await repo.update_item(
                alice, new_item(space, [], parse_item({"kind": "task", "title": "x"}), NOW)
            )
    got = await stored(engine, alice, space)
    assert [(i.position, isinstance(i.data, TaskData) and i.data.done) for i in got] == [
        (0, True),
        (1, False),
    ]


async def test_deleting_a_measure_deletes_its_results_and_says_which(
    engine: AsyncEngine, alice: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    a = await add(
        engine, alice, space, {"kind": "measure", "label": "A", "unit": "count", "adds_up": True}
    )
    b = await add(
        engine, alice, space, {"kind": "measure", "label": "B", "unit": "count", "adds_up": True}
    )
    ra = [
        await add(
            engine,
            alice,
            space,
            {"kind": "result", "measure_id": str(a.id), "value": "3", "on": "2026-12-01"},
        )
        for _ in range(2)
    ]
    rb = await add(
        engine,
        alice,
        space,
        {"kind": "result", "measure_id": str(b.id), "value": "4", "on": "2026-12-01"},
    )
    before = await stored(engine, alice, space)
    expected = ids_removed_with(before, a.id)
    async with repo_for(engine, alice) as repo:
        assert (
            await repo.remove_item(alice, space.id, a.id) == expected == {a.id, *(r.id for r in ra)}
        )
        assert await repo.remove_item(alice, space.id, a.id) == set()
    assert [i.id for i in await stored(engine, alice, space)] == [b.id, rb.id]


async def test_a_result_needs_a_measure_of_its_own_space(
    engine: AsyncEngine, alice: UserId
) -> None:
    one, two = make(alice, "One"), make(alice, "Two")
    async with repo_for(engine, alice) as repo:
        await repo.create(one)
        await repo.create(two)
    measure = await add(
        engine, alice, one, {"kind": "measure", "label": "A", "unit": "count", "adds_up": True}
    )
    stray = new_item(
        two,
        [measure],  # the domain was shown the wrong space's items
        parse_item(
            {"kind": "result", "measure_id": str(measure.id), "value": "1", "on": "2026-12-01"}
        ),
        NOW,
    )
    async with repo_for(engine, alice) as repo:
        with pytest.raises((InvalidInput, IntegrityError)):
            await repo.add_item(alice, stray)


async def test_at_most_two_hundred_items_in_a_space(engine: AsyncEngine, alice: UserId) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
        items: list[Item] = []
        for n in range(MAX_ITEMS):
            item = new_item(space, items, parse_item({"kind": "note", "text": f"n{n}"}), NOW)
            items.append(await repo.add_item(alice, item))
        extra = Item(
            ItemId(uuid4()),
            space.id,
            MAX_ITEMS,
            parse_item({"kind": "note", "text": "x"}),
            NOW,
            NOW,
        )
        with pytest.raises(Conflict, match="200"):
            await repo.add_item(alice, extra)
        assert len(await repo.items(alice, space.id)) == MAX_ITEMS


async def test_the_next_position_is_taken_from_the_database_not_the_caller(
    engine: AsyncEngine, alice: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    # Two devices each add after reading an empty list: both would say position 0.
    a = await add(engine, alice, space, {"kind": "note", "text": "a"})
    stale = new_item(space, [], parse_item({"kind": "note", "text": "b"}), NOW)
    assert stale.position == 0
    async with repo_for(engine, alice) as repo:
        b = await repo.add_item(alice, stale)
    assert (a.position, b.position) == (0, 1)


# --- another user's rows -------------------------------------------------------------------------


async def test_another_users_space_reads_as_absent_and_cannot_be_touched(
    engine: AsyncEngine, alice: UserId, bob: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    note = await add(engine, alice, space, {"kind": "note", "text": "private"})
    async with repo_for(engine, bob) as repo:
        assert await repo.get(bob, space.id) is None
        assert await repo.get(alice, space.id) is None  # even asked for by the right id
        assert await repo.list_for(bob) == []
        assert await repo.items(alice, space.id) == []
        assert await repo.delete(alice, space.id) is False
        assert await repo.remove_item(alice, space.id, note.id) == set()
        with pytest.raises((NotFound, DBAPIError)):
            await repo.add_item(
                bob, new_item(space, [], parse_item({"kind": "note", "text": "x"}), NOW)
            )
        with pytest.raises(NotFound):
            await repo.save(edit_space(space, [], NOW, title="Mine now"), expected_version=1)
    async with repo_for(engine, alice) as repo:
        assert await repo.get(alice, space.id) == space
        assert len(await repo.items(alice, space.id)) == 1


async def test_postgres_refuses_a_space_row_for_another_user(
    engine: AsyncEngine, alice: UserId, bob: UserId
) -> None:
    space = make(bob)
    async with engine.connect() as db:
        async with db.begin():
            await db.execute(
                text("SELECT set_config('app.user_id', :id, true)"), {"id": str(alice)}
            )
            with pytest.raises(DBAPIError, match="row-level security"):
                await SqlSpaceRepository(db).create(space)


# --- a linked transaction -------------------------------------------------------------------------


async def test_a_cost_links_a_transaction_once_per_space(
    engine: AsyncEngine, uow: UowFactory, alice: UserId
) -> None:
    one, two = make(alice, "One"), make(alice, "Two")
    async with repo_for(engine, alice) as repo:
        await repo.create(one)
        await repo.create(two)
    tx = await spend(uow, alice, "40")
    link = {"kind": "cost", "label": "Cake", "linked": True, "transaction_id": str(tx)}
    await add(engine, alice, one, link)
    await add(engine, alice, two, link)  # another space may link it too
    stray = Item(ItemId(uuid4()), one.id, 1, parse_item({**link, "label": "Cake again"}), NOW, NOW)
    async with repo_for(engine, alice) as repo:
        with pytest.raises(Conflict, match="already"):
            await repo.add_item(alice, stray)


async def test_only_the_users_own_money_out_can_be_linked(
    engine: AsyncEngine, uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    theirs = await spend(uow, bob, "9")
    earned = (
        await log_transaction(
            uow(), alice, NewTransaction(Direction.IN, Money.of("50", "SGD"), NOW)
        )
    ).id
    gone = await spend(uow, alice, "7")
    await delete_transaction(uow(), alice, gone)
    for tx, why in (
        (theirs, "not found"),
        (uuid4(), "not found"),
        (earned, "spent"),
        (gone, "deleted"),
    ):
        item = Item(
            ItemId(uuid4()),
            space.id,
            0,
            parse_item({"kind": "cost", "label": "x", "linked": True, "transaction_id": str(tx)}),
            NOW,
            NOW,
        )
        async with repo_for(engine, alice) as repo:
            with pytest.raises(InvalidInput, match=why):
                await repo.add_item(alice, item)
    assert await stored(engine, alice, space) == []


async def test_postgres_itself_refuses_another_users_transaction_and_a_second_link(
    engine: AsyncEngine, admin_engine: AsyncEngine, uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    """Past the repository: the composite foreign key and the unique index hold on their own."""
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    theirs = await spend(uow, bob, "9")
    mine = await spend(uow, alice, "9")
    insert = text(
        "INSERT INTO space_items (id, user_id, space_id, kind, position, data, transaction_id) "
        'VALUES (:id, :user, :space, \'cost\', :pos, \'{"label": "x", "linked": true}\', :tx)'
    )

    async def put(tx: UUID, pos: int) -> None:
        async with admin_engine.connect() as db:
            async with db.begin():
                await db.execute(
                    insert, {"id": uuid4(), "user": alice, "space": space.id, "pos": pos, "tx": tx}
                )

    with pytest.raises(IntegrityError, match="fk_space_items_transaction_id_user_id_transactions"):
        await put(theirs, 0)
    await put(mine, 0)
    with pytest.raises(IntegrityError, match="uq_space_items_space_id_transaction_id"):
        await put(mine, 1)


async def test_postgres_itself_keeps_a_result_with_a_measure_of_the_same_space(
    engine: AsyncEngine, admin_engine: AsyncEngine, alice: UserId
) -> None:
    one, two = make(alice, "One"), make(alice, "Two")
    async with repo_for(engine, alice) as repo:
        await repo.create(one)
        await repo.create(two)
    measure = await add(
        engine, alice, one, {"kind": "measure", "label": "A", "unit": "count", "adds_up": True}
    )
    insert = text(
        "INSERT INTO space_items (id, user_id, space_id, kind, position, data, measure_id) "
        "VALUES (:id, :user, :space, :kind, 5, '{}', :measure)"
    )

    async def put(space: Space, kind: str, measure_id: UUID | None) -> None:
        async with admin_engine.connect() as db:
            async with db.begin():
                await db.execute(
                    insert,
                    {
                        "id": uuid4(),
                        "user": alice,
                        "space": space.id,
                        "kind": kind,
                        "measure": measure_id,
                    },
                )

    with pytest.raises(IntegrityError, match="fk_space_items_measure_id_space_id_space_items"):
        await put(two, "result", measure.id)
    with pytest.raises(IntegrityError, match="ck_space_items_result_has_measure"):
        await put(one, "result", None)
    with pytest.raises(IntegrityError, match="ck_space_items_result_has_measure"):
        await put(one, "note", measure.id)


async def test_a_linked_cost_reads_its_amount_from_the_ledger_every_time(
    engine: AsyncEngine, uow: UowFactory, alice: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    tx = await spend(uow, alice, "40")
    await add(
        engine,
        alice,
        space,
        {"kind": "cost", "label": "Cake", "linked": True, "transaction_id": str(tx)},
    )
    async with repo_for(engine, alice) as repo:
        assert await repo.linked_amounts(alice, [tx, uuid4()]) == {tx: Money.of("40", "SGD")}
    await edit_transaction(uow(), alice, tx, TransactionChanges(amount=Money.of("45.5", "SGD")))
    async with repo_for(engine, alice) as repo:
        assert await repo.linked_amounts(alice, [tx]) == {tx: Money.of("45.5", "SGD")}
        assert await repo.linked_amounts(alice, []) == {}
    # Nothing was copied into the item.
    cost = (await stored(engine, alice, space))[0].data
    assert isinstance(cost, CostData) and cost.amount is None and cost.currency is None


async def test_a_deleted_transaction_is_left_out_so_the_cost_reads_as_removed(
    engine: AsyncEngine, uow: UowFactory, alice: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    tx = await spend(uow, alice, "40")
    await add(
        engine,
        alice,
        space,
        {"kind": "cost", "label": "Cake", "linked": True, "transaction_id": str(tx)},
    )
    await delete_transaction(uow(), alice, tx)
    async with repo_for(engine, alice) as repo:
        assert await repo.linked_amounts(alice, [tx]) == {}
    cost = (await stored(engine, alice, space))[0]
    assert isinstance(cost.data, CostData) and cost.data.transaction_id == tx  # still linked


async def test_a_transaction_deleted_for_good_clears_the_link_and_the_cost_stays(
    engine: AsyncEngine, admin_engine: AsyncEngine, uow: UowFactory, alice: UserId
) -> None:
    space = make(alice)
    async with repo_for(engine, alice) as repo:
        await repo.create(space)
    tx = await spend(uow, alice, "40")
    await add(
        engine,
        alice,
        space,
        {"kind": "cost", "label": "Cake", "linked": True, "transaction_id": str(tx)},
    )
    async with admin_engine.connect() as db:
        async with db.begin():
            # As the ledger does when it merges wallets: the history goes, then the row.
            for sql in (
                "DELETE FROM transaction_revisions WHERE transaction_id = :t",
                "DELETE FROM transactions WHERE id = :t",
            ):
                await db.execute(text(sql), {"t": tx})
    cost = (await stored(engine, alice, space))[0]
    assert isinstance(cost.data, CostData)
    assert cost.data.linked is True and cost.data.transaction_id is None
    assert cost.data.label == "Cake"


# --- export and deletion --------------------------------------------------------------------------


async def test_a_users_spaces_are_exported_and_erased_with_them_and_only_them(
    engine: AsyncEngine, uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    mine, theirs = make(alice, tracks_body=True), make(bob, "Bob's")
    for user, space in ((alice, mine), (bob, theirs)):
        async with repo_for(engine, user) as repo:
            await repo.create(space)
    tx = await spend(uow, alice, "40")
    m = await add(engine, alice, mine, {"kind": "measure", "label": "Weight", "unit": "number"})
    await add(
        engine,
        alice,
        mine,
        {"kind": "result", "measure_id": str(m.id), "value": "72.4", "on": "2026-12-01"},
    )
    await add(
        engine,
        alice,
        mine,
        {"kind": "cost", "label": "Cake", "linked": True, "transaction_id": str(tx)},
    )
    await add(engine, bob, theirs, {"kind": "note", "text": "secret"})

    async with engine.connect() as db:
        async with db.begin():
            data = SqlUserData(db)
            spaces = await data.rows(alice, "spaces")
            items = await data.rows(alice, "space_items")
    assert [r["title"] for r in spaces] == ["Spring 10k"]
    assert spaces[0]["tracks_body"] is True
    assert sorted(r["kind"] for r in items) == ["cost", "measure", "result"]
    assert {r["user_id"] for r in items} == {alice}
    assert next(r for r in items if r["kind"] == "cost")["transaction_id"] == tx
    assert next(r for r in items if r["kind"] == "result")["data"]["value"] == "72.4"

    async with engine.connect() as db:
        async with db.begin():
            await SqlUserData(db).erase(alice, chat_thread="t-alice")
    async with repo_for(engine, None) as repo:
        assert await repo.list_for(alice) == []
        assert await repo.items(alice, mine.id) == []
        assert [s.id for s in await repo.list_for(bob)] == [theirs.id]
        assert len(await repo.items(bob, theirs.id)) == 1


async def test_a_body_tracking_result_holds_no_words_of_the_users() -> None:
    """A result is a number, a day and the measure it belongs to: nothing the user typed that
    could reach a log, and its repr shows none of it either."""
    measure = uuid4()
    result = ResultData(measure_id=measure, value=Decimal("72.4"), on=date(2026, 12, 1))
    assert set(result.model_dump()) == {"kind", "measure_id", "value", "on"}
    assert "Weight" not in repr(
        Item(
            ItemId(uuid4()),
            SpaceId(uuid4()),
            0,
            parse_item({"kind": "measure", "label": "Weight", "unit": "number"}),
            datetime.now(UTC),
            datetime.now(UTC),
        )
    )
