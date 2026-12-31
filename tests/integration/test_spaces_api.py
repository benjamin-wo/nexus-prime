"""Spaces, use cases and API (ADR 0009, plan step 3.3), against a real Postgres through the real
app: the switches, opening and listing, every change with its Undo, the same request sent twice
(and at the same moment), someone else's rows, Health consent, linked costs, deletion, and what
the logs and errors never hold. Every name and figure here is made up."""

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from httpx import Response
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.application import gym as gym_cases
from nexus.application import health as health_cases
from nexus.application import spaces as space_cases
from nexus.application import transactions as tx_cases
from nexus.application.features import SPACES, set_feature
from nexus.application.transactions import NewTransaction, log_transaction
from nexus.domain.blocks import Look, parse_layout, validate_layout
from nexus.domain.errors import Conflict, ConsentRequired, InvalidInput, NotFound
from nexus.domain.health import SampleKind
from nexus.domain.ledger import Direction, UserId
from nexus.domain.money import Money
from nexus.domain.spaces import (
    Item,
    ItemId,
    SpaceId,
    SpaceStatus,
    block_items,
    new_item,
    new_space,
    parse_item,
)
from nexus.main import Overrides, create_app
from nexus.settings import Settings
from tests.fakes import FakeTelegram, models, scripted
from tests.integration.conftest import APP_ROLE, UowFactory, make_user
from tests.integration.test_web_api import MEMBER, ORIGIN, OWNER, TOKEN, Browser, Clock

pytestmark = pytest.mark.integration

NOW = datetime(
    2026, 12, 28, 23, 30, tzinfo=UTC
)  # 12:30 on the 29th in Auckland, still the 28th in UTC
OTHER = 777


async def person(uow: UowFactory, telegram_id: int, *, spaces: bool = True) -> UserId:
    """A user who can sign in to the web app, with the spaces switch on unless told not to."""
    user = await make_user(uow, telegram_id)
    async with uow() as work:
        await work.ledger.grant_web_access(user, NOW)
        await work.commit()
    if spaces:
        await set_feature(uow(), user, SPACES, True, set_by="test", now=NOW)
    return user


@asynccontextmanager
async def running(url: str, *, spaces: bool = True) -> AsyncIterator[tuple[Any, Browser, Clock]]:
    clock = Clock(NOW)
    app = create_app(
        Settings(
            _env_file=None,
            database_url=url,
            db_app_role=APP_ROLE,
            telegram_bot_token=TOKEN,
            telegram_webhook_secret="hook",
            admin_telegram_chat_id=OWNER,
            telegram_allowed_user_ids=(MEMBER, OTHER),
            web_origin=ORIGIN,
            default_timezone="UTC",
            spaces_enabled=spaces,
        ),
        Overrides(
            models=models(scripted()),  # an empty script: any model call would fail
            telegram=cast(Any, FakeTelegram()),
            checkpointer=InMemorySaver(),
            clock=lambda: clock.now,
        ),
    )
    async with app.router.lifespan_context(app):
        yield app, Browser(app, clock), clock


def op() -> str:
    return str(uuid4())


RUN = {
    "kind": "measure",
    "label": "10k time",
    "unit": "distance_time",
    "distance_m": 10000,
    "target": "3000",
}
BOOKS = {"kind": "measure", "label": "Books read", "unit": "count", "target": "24", "adds_up": True}


class DraftItem:
    """An item of a test draft: its short name and raw data (a result names its measure by it)."""

    def __init__(self, ref: str, data: dict[str, Any]) -> None:
        self.ref, self.data = ref, data


def build(
    user: UserId,
    title: str = "Spring 10k",
    items: Sequence[DraftItem] = (),
    layout: dict[str, Any] | None = None,
    **kw: Any,
) -> tuple[Any, list[Item]]:
    """What ``agent.space_draft`` hands over: a checked space and its items, with real ids and
    the layout naming them."""
    space = new_space(user_id=user, title=title, look=Look.TRACK, now=NOW, **kw)
    ids = {i.ref: ItemId(uuid4()) for i in items}
    made: list[Item] = []
    for entry in sorted(items, key=lambda e: e.data["kind"] == "result"):
        raw = dict(entry.data)
        if raw.get("measure_id") in ids:
            raw["measure_id"] = str(ids[raw["measure_id"]])
        made.append(new_item(space, made, parse_item(raw), NOW, id=ids[entry.ref]))
    if layout is not None:
        blocks = [
            {**b, "items": [str(ids[i]) for i in b.get("items", [])]} for b in layout["blocks"]
        ]
        space = replace(space, layout=validate_layout({"blocks": blocks}, block_items(made)))
    return space, made


async def make_space(
    uow: UowFactory,
    user: UserId,
    title: str = "Spring 10k",
    items: Sequence[DraftItem] = (),
    layout: dict[str, Any] | None = None,
    **kw: Any,
) -> space_cases.Change:
    space, made = build(user, title, items, layout, **kw)
    return await space_cases.create_space(uow(), user, space, made, op_id=uuid4(), now=NOW)


def sid(change: space_cases.Change) -> SpaceId:
    return change.view.space.id


async def spend(
    uow: UowFactory, user: UserId, amount: str = "40.00", direction: Direction = Direction.OUT
) -> UUID:
    tx = await log_transaction(uow(), user, NewTransaction(direction, Money.of(amount, "SGD"), NOW))
    return tx.id


# --- the two switches ---------------------------------------------------------------------------


async def test_spaces_are_off_for_everyone_until_both_switches_are_on(
    empty_database_url: str, uow: UowFactory
) -> None:
    await person(uow, OWNER, spaces=False)
    await person(uow, MEMBER)
    async with running(empty_database_url, spaces=False) as (app, browser, _):  # the kill switch
        assert (await browser.get("/api/spaces")).status_code == 404  # not even a 401
        assert (await browser.login(MEMBER)).json()["spaces_enabled"] is False
        assert (await browser.get("/api/spaces")).status_code == 404
        assert (await browser.get(f"/api/spaces/{uuid4()}")).status_code == 404
        assert (await browser.send("POST", "/api/spaces/undo", {"token": op()})).status_code == 404
    async with running(empty_database_url) as (app, browser, _):
        assert (await browser.get("/api/spaces")).status_code == 401  # on, but not signed in
        owner = Browser(app, browser.clock)  # on globally, but no switch of their own
        assert (await owner.login(OWNER)).json()["spaces_enabled"] is False
        assert (await owner.get("/api/me")).json()["spaces_enabled"] is False
        assert (await owner.get("/api/spaces")).status_code == 404
        assert (await owner.get("/api/config")).json().get("spaces_enabled") is None
        assert (await browser.login(MEMBER)).json()["spaces_enabled"] is True
        assert (await browser.get("/api/me")).json()["spaces_enabled"] is True
        assert (await browser.get("/api/spaces")).json() == {"spaces": []}


# --- open and list ------------------------------------------------------------------------------


async def test_a_space_opens_with_the_users_own_today_and_figures_and_no_model_call(
    empty_database_url: str, uow: UowFactory, admin_engine: AsyncEngine
) -> None:
    me = await person(uow, MEMBER)
    async with admin_engine.begin() as db:
        await db.execute(
            text(
                "UPDATE users SET timezone = 'Pacific/Auckland', home_currency = 'NZD' "
                "WHERE id = :u"
            ),
            {"u": me},
        )
    made = await make_space(
        uow,
        me,
        items=[
            DraftItem("m1", RUN),
            DraftItem(
                "r1", {"kind": "result", "measure_id": "m1", "value": "3300", "on": "2026-12-20"}
            ),
            DraftItem("t1", {"kind": "task", "title": "Book the race", "due": "2026-12-30"}),
        ],
        layout={
            "blocks": [
                {"block": "race", "version": 1, "items": ["m1"], "heading": "The 10k"},
                {"block": "list", "version": 1, "kinds": ["task"], "heading": "To do"},
            ]
        },
        goal_date=date(2027, 3, 1),
        budget=Money.of("500", "NZD"),
    )
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        response = await browser.get(f"/api/spaces/{sid(made)}")
        assert response.status_code == 200
        body = response.json()
        assert body["today"] == "2026-12-29"  # Auckland's day; UTC is still the 28th
        assert body["version"] == 1
        assert body["budget"] == {"amount": "500.0000", "currency": "NZD"}
        assert body["tracks_body"] is False
        assert body["look"] == "track" and body["status"] == "active"
        assert body["goal_date"] == "2027-03-01" and body["goal_text"]
        assert [b["block"] for b in body["blocks"]] == ["race", "list"]
        assert body["blocks"][0]["heading"] == "The 10k"
        assert {i["kind"] for i in body["items"]} == {"measure", "result", "task"}
        measure = next(i for i in body["items"] if i["kind"] == "measure")
        assert measure["data"]["target"] == "3000.0000" or measure["data"]["target"] == "3000"
        assert set(body) >= {"id", "title", "updated_at", "version", "today", "blocks", "items"}


async def test_the_list_has_active_spaces_first_then_archived_and_only_the_users_own(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    other = await person(uow, OTHER)
    old = await make_space(uow, me, "Old party")
    await space_cases.archive_space(uow(), me, sid(old), op_id=uuid4(), now=NOW)
    await make_space(uow, me, "New party")
    await make_space(uow, other, "Not yours")
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        rows = (await browser.get("/api/spaces")).json()["spaces"]
        assert [(r["title"], r["status"]) for r in rows] == [
            ("New party", "active"),
            ("Old party", "archived"),
        ]
        assert set(rows[0]) == {
            "id",
            "title",
            "look",
            "goal_date",
            "goal_text",
            "status",
            "updated_at",
        }


async def test_someone_elses_space_item_and_token_read_as_not_found(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    other = await person(uow, OTHER)
    theirs = await make_space(
        uow, other, "Theirs", items=[DraftItem("t1", {"kind": "task", "title": "Hide it"})]
    )
    item = theirs.changed[0]
    token = (
        await space_cases.add_item(
            uow(), other, sid(theirs), {"kind": "note", "text": "private"}, op_id=uuid4(), now=NOW
        )
    ).undo
    assert token is not None
    s = f"/api/spaces/{sid(theirs)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        calls: list[Response] = [
            await browser.get(s),
            await browser.send("PATCH", s, {"op_id": op(), "version": 1, "title": "Mine now"}),
            await browser.send(
                "POST", f"{s}/items", {"op_id": op(), "item": {"kind": "note", "text": "x"}}
            ),
            await browser.send(
                "PATCH", f"{s}/items/{item}", {"op_id": op(), "changes": {"done": True}}
            ),
            await browser.send("DELETE", f"{s}/items/{item}?op_id={op()}"),
            await browser.send("POST", f"{s}/archive", {"op_id": op()}),
            await browser.send("POST", f"{s}/restore", {"op_id": op()}),
            await browser.send("DELETE", s),
            await browser.send("POST", "/api/spaces/undo", {"token": token.token}),
            await browser.get(f"/api/spaces/{uuid4()}"),
            await browser.get("/api/spaces/not-an-id"),
            await browser.send("POST", "/api/spaces/undo", {"token": "not-a-token"}),
        ]
        assert [r.status_code for r in calls] == [404] * len(calls)
    assert (await space_cases.get_space(uow(), other, sid(theirs), now=NOW)).space.title == "Theirs"
    with pytest.raises(NotFound):
        await space_cases.get_space(uow(), me, sid(theirs), now=NOW)


# --- every change and its Undo ------------------------------------------------------------------


async def test_adding_an_item_returns_an_undo_that_takes_exactly_it_away_once(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(
        uow, me, items=[DraftItem("t1", {"kind": "task", "title": "Book the race"})]
    )
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        added = await browser.send("POST", f"{s}/items", {"op_id": op(), "item": RUN})
        assert added.status_code == 200
        body = added.json()
        assert [i["kind"] for i in body["space"]["items"]] == ["task", "measure"]
        assert body["changed"] == [body["space"]["items"][1]["id"]]
        assert body["undo"]["token"] and body["undo"]["label"]
        assert body["space"]["version"] == 2
        undone = await browser.send("POST", "/api/spaces/undo", {"token": body["undo"]["token"]})
        assert undone.status_code == 200
        assert [i["kind"] for i in undone.json()["space"]["items"]] == ["task"]  # the task stays
        again = await browser.send("POST", "/api/spaces/undo", {"token": body["undo"]["token"]})
        assert again.status_code == 409
        assert "already used" in again.json()["detail"]


async def test_undo_refuses_instead_of_overwriting_when_the_thing_changed_since(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(
        uow, me, items=[DraftItem("t1", {"kind": "task", "title": "Book the race"})]
    )
    task = made.changed[0]
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        first = await browser.send(
            "PATCH", f"{s}/items/{task}", {"op_id": op(), "changes": {"title": "Pay the fee"}}
        )
        second = await browser.send(
            "PATCH", f"{s}/items/{task}", {"op_id": op(), "changes": {"done": True}}
        )
        assert first.json()["undo"] and second.json()["undo"]
        refused = await browser.send(
            "POST", "/api/spaces/undo", {"token": first.json()["undo"]["token"]}
        )
        assert refused.status_code == 409
        assert "changed since" in refused.json()["detail"]
        now = (await browser.get(s)).json()["items"][0]["data"]
        assert now["title"] == "Pay the fee" and now["done"] is True  # nothing was overwritten
        # The later change can be undone; then the earlier one, as nothing changed since.
        assert (
            await browser.send(
                "POST", "/api/spaces/undo", {"token": second.json()["undo"]["token"]}
            )
        ).status_code == 200
        assert (
            await browser.send("POST", "/api/spaces/undo", {"token": first.json()["undo"]["token"]})
        ).status_code == 200
        assert (await browser.get(s)).json()["items"][0]["data"]["title"] == "Book the race"


async def test_a_change_to_one_item_does_not_stop_the_undo_of_another(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me)
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        a = await browser.send(
            "POST", f"{s}/items", {"op_id": op(), "item": {"kind": "task", "title": "One"}}
        )
        await browser.send(
            "POST", f"{s}/items", {"op_id": op(), "item": {"kind": "task", "title": "Two"}}
        )
        undone = await browser.send(
            "POST", "/api/spaces/undo", {"token": a.json()["undo"]["token"]}
        )
        assert undone.status_code == 200
        assert [i["data"]["title"] for i in undone.json()["space"]["items"]] == ["Two"]


async def test_undoing_a_removal_puts_the_item_back_where_it_was(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    tasks = [{"kind": "task", "title": t} for t in ("One", "Two", "Three")]
    made = await make_space(
        uow, me, items=[DraftItem(f"t{n}", t) for n, t in enumerate(tasks, start=1)]
    )
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        gone = await browser.send("DELETE", f"{s}/items/{made.changed[0]}?op_id={op()}")
        assert gone.status_code == 200, gone.text
        undone = await browser.send(
            "POST", "/api/spaces/undo", {"token": gone.json()["undo"]["token"]}
        )
        titles = [i["data"]["title"] for i in undone.json()["space"]["items"]]
        assert titles == ["One", "Two", "Three"]


async def test_removing_a_measure_removes_its_results_and_undo_puts_them_all_back(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(
        uow,
        me,
        items=[
            DraftItem("m1", RUN),
            DraftItem(
                "r1", {"kind": "result", "measure_id": "m1", "value": "3300", "on": "2026-12-20"}
            ),
            DraftItem(
                "r2", {"kind": "result", "measure_id": "m1", "value": "3200", "on": "2026-12-27"}
            ),
            DraftItem("t1", {"kind": "task", "title": "Rest"}),
        ],
    )
    measure = next(i for i in made.view.items if i.data.kind == "measure").id
    s = f"/api/spaces/{sid(made)}"
    before = (await space_cases.get_space(uow(), me, sid(made), now=NOW)).items
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        gone = await browser.send("DELETE", f"{s}/items/{measure}?op_id={op()}")
        assert gone.status_code == 200
        assert len(gone.json()["changed"]) == 3  # the measure and its two results
        assert [i["kind"] for i in gone.json()["space"]["items"]] == ["task"]
        back = await browser.send(
            "POST", "/api/spaces/undo", {"token": gone.json()["undo"]["token"]}
        )
        assert back.status_code == 200
        restored = back.json()["space"]["items"]
        assert {i["id"] for i in restored} == {str(i.id) for i in before}
        assert sorted(i["kind"] for i in restored) == ["measure", "result", "result", "task"]
        # Gone for good once a result was added back by hand? Not here: the same ids, so a layout
        # that named the measure draws it again.


async def test_undo_of_a_removal_is_refused_when_the_space_no_longer_fits_it(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    tx = await spend(uow, me)
    made = await make_space(uow, me)
    cost = await space_cases.add_item(
        uow(),
        me,
        sid(made),
        {"kind": "cost", "label": "Race fee", "linked": True, "transaction_id": str(tx)},
        op_id=uuid4(),
        now=NOW,
    )
    removed = await space_cases.remove_item(
        uow(), me, sid(made), cost.changed[0], op_id=uuid4(), now=NOW
    )
    assert removed.undo is not None
    await tx_cases.delete_transaction(uow(), me, tx)
    with pytest.raises(Conflict, match="no longer fits"):
        await space_cases.undo(uow(), me, removed.undo.token, now=NOW)


async def test_changing_the_space_checks_the_version_and_undo_puts_the_title_back(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me, goal_date=date(2027, 3, 1), budget=Money.of("500", "SGD"))
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        stale = await browser.send("PATCH", s, {"op_id": op(), "version": 7, "title": "Autumn 10k"})
        assert stale.status_code == 409
        assert "Reload" in stale.json()["detail"]
        ok = await browser.send(
            "PATCH",
            s,
            {
                "op_id": op(),
                "version": 1,
                "title": "Autumn 10k",
                "goal_date": None,
                "look": "party",
                "budget": {"amount": "750", "currency": "SGD"},
            },
        )
        assert ok.status_code == 200
        body = ok.json()["space"]
        assert (
            body["title"],
            body["goal_date"],
            body["goal_text"],
            body["look"],
            body["version"],
        ) == (
            "Autumn 10k",
            None,
            None,
            "party",
            2,
        )
        assert body["budget"]["amount"] == "750.0000"
        assert ok.json()["changed"] == []
        back = await browser.send("POST", "/api/spaces/undo", {"token": ok.json()["undo"]["token"]})
        assert back.status_code == 200
        restored = back.json()["space"]
        assert (restored["title"], restored["goal_date"], restored["look"]) == (
            "Spring 10k",
            "2027-03-01",
            "track",
        )
        assert restored["budget"]["amount"] == "500.0000"
        # A change that is a refusal says so in a sentence; nothing is saved.
        assert (
            await browser.send("PATCH", s, {"op_id": op(), "version": 3, "look": "neon"})
        ).status_code == 422
        assert (
            await browser.send("PATCH", s, {"op_id": op(), "version": 3, "title": None})
        ).status_code == 422
        assert (
            await browser.send(
                "PATCH",
                s,
                {"op_id": op(), "version": 3, "budget": {"amount": "-5", "currency": "SGD"}},
            )
        ).status_code == 422
        assert (await browser.get(s)).json()["version"] == 3


async def test_undo_of_a_title_change_is_refused_once_the_title_changed_again(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me)
    one = await space_cases.change_space(
        uow(),
        me,
        sid(made),
        space_cases.SpaceEdit(title="Second"),
        op_id=uuid4(),
        version=1,
        now=NOW,
    )
    await space_cases.change_space(
        uow(),
        me,
        sid(made),
        space_cases.SpaceEdit(title="Third"),
        op_id=uuid4(),
        version=None,
        now=NOW,
    )
    assert one.undo is not None
    with pytest.raises(Conflict, match="title changed since"):
        await space_cases.undo(uow(), me, one.undo.token, now=NOW)
    assert (await space_cases.get_space(uow(), me, sid(made), now=NOW)).space.title == "Third"


async def test_the_layout_can_be_changed_and_undone_and_a_bad_layout_is_refused(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me, items=[DraftItem("t1", {"kind": "task", "title": "Book"})])
    s = f"/api/spaces/{sid(made)}"
    layout = {
        "blocks": [{"block": "list", "version": 1, "kinds": ["task"], "heading": "Only tasks"}]
    }
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        bad = await browser.send(
            "PATCH", s, {"op_id": op(), "version": 1, "layout": {"blocks": [{"block": "sundial"}]}}
        )
        assert bad.status_code == 422
        ok = await browser.send("PATCH", s, {"op_id": op(), "version": 1, "layout": layout})
        assert [b["heading"] for b in ok.json()["space"]["blocks"]] == ["Only tasks"]
        back = await browser.send("POST", "/api/spaces/undo", {"token": ok.json()["undo"]["token"]})
        assert [b["heading"] for b in back.json()["space"]["blocks"]] == ["Everything", "Notes"]


async def test_archive_and_restore_each_have_an_undo_and_doing_nothing_has_none(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me)
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        archived = await browser.send("POST", f"{s}/archive", {"op_id": op()})
        assert archived.json()["space"]["status"] == "archived" and archived.json()["undo"]
        nothing = await browser.send("POST", f"{s}/archive", {"op_id": op()})
        assert nothing.json()["undo"] is None and nothing.json()["space"]["version"] == 2
        back = await browser.send(
            "POST", "/api/spaces/undo", {"token": archived.json()["undo"]["token"]}
        )
        assert back.json()["space"]["status"] == "active"
        again = await browser.send("POST", f"{s}/archive", {"op_id": op()})
        restored = await browser.send("POST", f"{s}/restore", {"op_id": op()})
        assert restored.json()["space"]["status"] == "active"
        undone = await browser.send(
            "POST", "/api/spaces/undo", {"token": restored.json()["undo"]["token"]}
        )
        assert undone.json()["space"]["status"] == "archived"
        assert again.status_code == 200


async def test_restoring_past_twenty_active_spaces_says_so(uow: UowFactory) -> None:
    me = await person(uow, MEMBER)
    first = await make_space(uow, me, "First")
    await space_cases.archive_space(uow(), me, sid(first), op_id=uuid4(), now=NOW)
    for n in range(20):
        await make_space(uow, me, f"Space {n}")
    with pytest.raises(Conflict, match="20 active"):
        await space_cases.restore_space(uow(), me, sid(first), op_id=uuid4(), now=NOW)
    with pytest.raises(Conflict, match="20 active"):
        await make_space(uow, me, "One too many")


async def test_undo_expires_after_a_day(empty_database_url: str, uow: UowFactory) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me)
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, clock):
        await browser.login(MEMBER)
        added = await browser.send(
            "POST", f"{s}/items", {"op_id": op(), "item": {"kind": "task", "title": "Late"}}
        )
        clock.now = NOW + timedelta(hours=25)
        late = await browser.send(
            "POST", "/api/spaces/undo", {"token": added.json()["undo"]["token"]}
        )
        assert late.status_code == 409 and "expired" in late.json()["detail"]
        assert len((await browser.get(s)).json()["items"]) == 1


# --- the same request, once ---------------------------------------------------------------------


async def test_the_same_op_id_changes_things_once_also_at_the_same_moment(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me)
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        same = op()
        body = {"op_id": same, "item": {"kind": "task", "title": "Once"}}
        results = await asyncio.gather(
            *(browser.send("POST", f"{s}/items", body) for _ in range(5))
        )
        assert [r.status_code for r in results] == [200] * 5
        assert len({r.json()["undo"]["token"] for r in results}) == 1
        assert len({tuple(r.json()["changed"]) for r in results}) == 1
        after = (await browser.get(s)).json()
        assert [i["data"]["title"] for i in after["items"]] == ["Once"]
        assert after["version"] == 2
        later = await browser.send("POST", f"{s}/items", body)  # and again afterwards
        assert later.json()["undo"] == results[0].json()["undo"]
        assert len((await browser.get(s)).json()["items"]) == 1
        # Different requests at the same moment all go through, one after the other.
        many = await asyncio.gather(
            *(
                browser.send(
                    "POST",
                    f"{s}/items",
                    {"op_id": op(), "item": {"kind": "task", "title": f"T{n}"}},
                )
                for n in range(4)
            )
        )
        assert [r.status_code for r in many] == [200] * 4
        assert len((await browser.get(s)).json()["items"]) == 5
        # An id used for a change to a different space is refused.
        other = await make_space(uow, me, "Other")
        reuse = await browser.send("POST", f"/api/spaces/{sid(other)}/items", body)
        assert reuse.status_code == 422


async def test_a_retried_patch_with_a_now_stale_version_answers_the_first_time_not_a_409(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me)
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        body = {"op_id": op(), "version": 1, "title": "Autumn 10k"}
        first = await browser.send("PATCH", s, body)
        retry = await browser.send("PATCH", s, body)  # the version is 2 by now
        assert (first.status_code, retry.status_code) == (200, 200)
        assert retry.json()["undo"] == first.json()["undo"]
        assert retry.json()["space"]["version"] == 2


async def test_an_undo_sent_twice_at_the_same_moment_takes_effect_once(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me)
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        added = await browser.send(
            "POST", f"{s}/items", {"op_id": op(), "item": {"kind": "task", "title": "Once"}}
        )
        token = {"token": added.json()["undo"]["token"]}
        results = await asyncio.gather(
            *(browser.send("POST", "/api/spaces/undo", token) for _ in range(3))
        )
        assert sorted(r.status_code for r in results) == [200, 409, 409]


# --- creating a space (from chat; not in the API) -----------------------------------------------


async def test_a_space_is_created_with_items_and_layout_in_one_transaction_and_once(
    uow: UowFactory,
) -> None:
    me = await person(uow, MEMBER)
    space, items = build(
        me,
        items=[
            DraftItem(
                "r1", {"kind": "result", "measure_id": "m1", "value": "3300", "on": "2026-12-20"}
            ),
            DraftItem("m1", RUN),
        ],
        layout={"blocks": [{"block": "race", "version": 1, "items": ["m1"], "heading": "The 10k"}]},
    )
    same = uuid4()
    first = await space_cases.create_space(uow(), me, space, items, op_id=same, now=NOW)
    again = await space_cases.create_space(uow(), me, space, items, op_id=same, now=NOW)
    assert again.view.space.id == first.view.space.id
    assert again.undo == first.undo
    assert len(await space_cases.list_spaces(uow(), me, now=NOW)) == 1
    assert [b["block"] for b in first.view.blocks] == ["race"]
    assert len(first.view.items) == 2 and len(first.changed) == 2


async def test_create_checks_the_draft_again_and_a_refused_one_stores_nothing(
    uow: UowFactory,
) -> None:
    me = await person(uow, MEMBER)
    other = await person(uow, OTHER)
    space, items = build(me, items=[DraftItem("t1", {"kind": "task", "title": "Book"})])
    # Someone else's space, a layout that no longer fits the items, a second space of the same id.
    theirs, _ = build(other)
    with pytest.raises(NotFound):
        await space_cases.create_space(uow(), me, theirs, [], op_id=uuid4(), now=NOW)
    wrong = parse_layout(
        {"blocks": [{"block": "race", "version": 1, "items": [], "heading": "No"}]}
    )
    with pytest.raises(InvalidInput):  # a race block needs a measure; there is none
        await space_cases.create_space(
            uow(), me, replace(space, layout=wrong), items, op_id=uuid4(), now=NOW
        )
    started = replace(space, status=SpaceStatus.ARCHIVED, archived_at=NOW)
    with pytest.raises(InvalidInput):
        await space_cases.create_space(uow(), me, started, items, op_id=uuid4(), now=NOW)
    assert await space_cases.list_spaces(uow(), me, now=NOW) == []


async def test_undo_of_a_creation_deletes_the_space_unless_it_changed_since(
    uow: UowFactory,
) -> None:
    me = await person(uow, MEMBER)
    first = await make_space(uow, me, "Take it back")
    assert first.undo is not None
    assert await space_cases.undo(uow(), me, first.undo.token, now=NOW) is None
    assert await space_cases.list_spaces(uow(), me, now=NOW) == []
    second = await make_space(uow, me, "Keep it")
    await space_cases.add_item(
        uow(), me, sid(second), {"kind": "task", "title": "x"}, op_id=uuid4(), now=NOW
    )
    assert second.undo is not None
    with pytest.raises(Conflict, match="changed since"):
        await space_cases.undo(uow(), me, second.undo.token, now=NOW)
    assert len(await space_cases.list_spaces(uow(), me, now=NOW)) == 1


# --- linked costs -------------------------------------------------------------------------------


async def test_a_linked_cost_needs_a_live_money_out_transaction_of_the_users_own(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    other = await person(uow, OTHER)
    out = await spend(uow, me, "40.00")
    money_in = await spend(uow, me, "100.00", Direction.IN)
    theirs = await spend(uow, other, "9.00")
    gone = await spend(uow, me, "5.00")
    await tx_cases.delete_transaction(uow(), me, gone)
    made = await make_space(uow, me)
    s = f"/api/spaces/{sid(made)}"

    def link(tx: UUID) -> dict[str, Any]:
        return {
            "op_id": op(),
            "item": {
                "kind": "cost",
                "label": "Race fee",
                "linked": True,
                "transaction_id": str(tx),
            },
        }

    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        for refused in (money_in, theirs, gone, uuid4()):
            assert (await browser.send("POST", f"{s}/items", link(refused))).status_code == 422
        assert (await browser.get(s)).json()["items"] == []
        ok = await browser.send("POST", f"{s}/items", link(out))
        assert ok.status_code == 200
        assert (
            await browser.send("POST", f"{s}/items", link(out))
        ).status_code == 409  # once per space
        # The amount is read from the ledger, not copied: it follows an edit there.
        assert "40" in str(ok.json()["space"]["blocks"])
        await tx_cases.edit_transaction(
            uow(), me, out, tx_cases.TransactionChanges(amount=Money.of("55.00", "SGD"))
        )
        assert "55" in str((await browser.get(s)).json()["blocks"])


async def test_deleting_a_space_keeps_the_linked_transactions_and_says_how_many(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    tx = await spend(uow, me)
    made = await make_space(uow, me, items=[DraftItem("t1", {"kind": "task", "title": "x"})])
    await space_cases.add_item(
        uow(),
        me,
        sid(made),
        {"kind": "cost", "label": "Fee", "linked": True, "transaction_id": str(tx)},
        op_id=uuid4(),
        now=NOW,
    )
    await space_cases.add_item(
        uow(),
        me,
        sid(made),
        {"kind": "cost", "label": "Plan", "amount": "20", "currency": "SGD"},
        op_id=uuid4(),
        now=NOW,
    )
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        gone = await browser.send("DELETE", s)
        assert (gone.status_code, gone.json()) == (200, {"linked_kept": 1})
        assert (await browser.get(s)).status_code == 404
        assert (await browser.send("DELETE", s)).status_code == 404
    async with uow() as work:
        kept = await work.ledger.get_transaction(me, tx)
        assert kept is not None and kept.deleted_at is None


# --- Health consent -----------------------------------------------------------------------------


async def test_a_space_that_tracks_the_body_needs_health_consent_to_create_change_and_show(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    with pytest.raises(ConsentRequired, match="Health agreement"):
        await make_space(uow, me, "Lose 5 kg", tracks_body=True)
    assert await space_cases.list_spaces(uow(), me, now=NOW) == []
    await gym_cases.give_consent(uow(), me, now=NOW)
    made = await make_space(uow, me, "Lose 5 kg", tracks_body=True)
    plain = await make_space(uow, me, "Spring 10k")
    s = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        assert (await browser.get(s)).status_code == 200
        added = await browser.send(
            "POST", f"{s}/items", {"op_id": op(), "item": {"kind": "note", "text": "Start"}}
        )
        assert added.status_code == 200
        await gym_cases.withdraw_consent(uow(), me)
        refused = [
            await browser.get(s),
            await browser.send("PATCH", s, {"op_id": op(), "version": 2, "title": "Other"}),
            await browser.send(
                "POST", f"{s}/items", {"op_id": op(), "item": {"kind": "note", "text": "More"}}
            ),
            await browser.send("POST", f"{s}/archive", {"op_id": op()}),
            await browser.send(
                "POST", "/api/spaces/undo", {"token": added.json()["undo"]["token"]}
            ),
        ]
        assert [r.status_code for r in refused] == [403] * 5
        assert "Health agreement" in refused[0].json()["detail"]
        # The list leaves it out; other spaces are untouched; and deleting never needs consent.
        assert [r["title"] for r in (await browser.get("/api/spaces")).json()["spaces"]] == [
            "Spring 10k"
        ]
        assert (await browser.get(f"/api/spaces/{sid(plain)}")).status_code == 200
        assert (
            await browser.send(
                "PATCH",
                f"/api/spaces/{sid(plain)}",
                {"op_id": op(), "version": 1, "title": "Spring 5k"},
            )
        ).status_code == 200
        assert (await browser.send("DELETE", s)).status_code == 200


# --- finding a similar space --------------------------------------------------------------------


async def test_find_similar_matches_active_spaces_by_title_or_subject_in_plain_words(
    uow: UowFactory,
) -> None:
    me = await person(uow, MEMBER)
    other = await person(uow, OTHER)
    race = await make_space(uow, me, "Spring 10k", items=[DraftItem("m1", RUN)])
    await make_space(uow, me, "Kitchen renovation")
    await make_space(uow, me, "Reading", items=[DraftItem("m1", BOOKS)])
    old = await make_space(uow, me, "Old 10k race")
    await space_cases.archive_space(uow(), me, sid(old), op_id=uuid4(), now=NOW)
    await make_space(uow, other, "Spring 10k run")

    def titles(found: list[space_cases.Match]) -> list[str]:
        return [m.space.title for m in found]

    assert titles(await space_cases.find_similar(uow(), me, "training for a 10k race")) == [
        "Spring 10k"
    ]
    assert titles(await space_cases.find_similar(uow(), me, "10k time")) == [
        "Spring 10k"
    ]  # a measure's label
    assert titles(await space_cases.find_similar(uow(), me, "renovating the kitchen")) == [
        "Kitchen renovation"
    ]
    assert titles(await space_cases.find_similar(uow(), me, "books read this year")) == ["Reading"]
    assert await space_cases.find_similar(uow(), me, "a birthday party for my dad") == []
    assert await space_cases.find_similar(uow(), me, "   ") == []
    best = (await space_cases.find_similar(uow(), me, "spring 10k"))[0]
    assert best.space.id == sid(race) and best.score == 1.0


async def test_find_similar_leaves_out_a_body_space_without_consent(uow: UowFactory) -> None:
    me = await person(uow, MEMBER)
    await gym_cases.give_consent(uow(), me, now=NOW)
    await make_space(uow, me, "Lose weight", tracks_body=True)
    assert len(await space_cases.find_similar(uow(), me, "lose weight")) == 1
    await gym_cases.withdraw_consent(uow(), me)
    assert await space_cases.find_similar(uow(), me, "lose weight") == []


# --- what is never in a log or an error ---------------------------------------------------------


async def test_a_refusal_and_the_logs_never_repeat_what_the_user_wrote(
    empty_database_url: str, uow: UowFactory, caplog: pytest.LogCaptureFixture
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me, "Spring 10k")
    s = f"/api/spaces/{sid(made)}"
    secret = "zxqvmarker"
    caplog.set_level(logging.DEBUG)
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        refused = [
            await browser.send(
                "POST",
                f"{s}/items",
                {"op_id": op(), "item": {"kind": "task", "title": secret * 20}},
            ),
            await browser.send(
                "POST",
                f"{s}/items",
                {"op_id": op(), "item": {"kind": "task", "title": "ok", "due": secret}},
            ),
            await browser.send(
                "POST",
                f"{s}/items",
                {
                    "op_id": op(),
                    "item": {"kind": "cost", "label": secret, "amount": "-1", "currency": "SGD"},
                },
            ),
            await browser.send("PATCH", s, {"op_id": op(), "version": 1, "title": secret * 20}),
            await browser.send(
                "PATCH",
                s,
                {"op_id": op(), "version": 1, "budget": {"amount": secret, "currency": "SGD"}},
            ),
        ]
        assert [r.status_code for r in refused] == [422] * 5
        for response in refused:
            assert secret not in response.text
    assert secret not in caplog.text


async def test_no_item_is_ever_added_to_a_space_without_a_version_bump(uow: UowFactory) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me)
    changed = await space_cases.add_item(
        uow(),
        me,
        sid(made),
        {"kind": "note", "text": "x"},
        op_id=uuid4(),
        now=NOW + timedelta(minutes=5),
    )
    assert changed.view.space.version == made.view.space.version + 1
    assert changed.view.space.updated_at == NOW + timedelta(minutes=5)


# --- an item no block shows -----------------------------------------------------------------------

RACE_PAGE = {"blocks": [{"block": "race", "version": 1, "items": ["run"], "heading": "The 10k"}]}


async def race_space(uow: UowFactory, me: UserId) -> SpaceId:
    made = await make_space(uow, me, items=[DraftItem("run", RUN)], layout=RACE_PAGE)
    return sid(made)


def shown(change: space_cases.Change) -> set[str]:
    return {i for b in change.view.blocks for i in b["itemIds"]}


@pytest.mark.parametrize(
    ("raw", "block", "heading"),
    [
        ({"kind": "person", "name": "Tom"}, "table", "People"),
        ({"kind": "cost", "label": "Hall", "amount": "300", "currency": "SGD"}, "layers", "Costs"),
        ({"kind": "note", "text": "Bring water"}, "notes", "Notes"),
        ({"kind": "task", "title": "Book the bus"}, "list", "Tasks"),
        ({"kind": "task", "title": "Book", "due": "2027-01-05"}, "flags", "Tasks"),
        (
            {"kind": "measure", "label": "Books read", "unit": "count", "adds_up": True},
            "trend",
            "Books read",
        ),
    ],
)
async def test_an_item_no_block_shows_gets_the_block_for_its_kind_and_one_undo_takes_both_away(
    uow: UowFactory, raw: dict[str, Any], block: str, heading: str
) -> None:
    me = await person(uow, MEMBER)
    space_id = await race_space(uow, me)
    added = await space_cases.add_item(uow(), me, space_id, raw, op_id=uuid4(), now=NOW)
    assert str(added.changed[0]) in shown(added)  # it can be seen, opened, edited, deleted
    assert [b["block"] for b in added.view.blocks][-1] == block
    assert added.view.blocks[-1]["heading"] == heading
    assert added.undo is not None
    undone = await space_cases.undo(uow(), me, added.undo.token, now=NOW)
    assert undone is not None
    assert [b["block"] for b in undone.blocks] == ["race"]
    assert [i.data.kind for i in undone.items] == ["measure"]


async def test_an_item_a_block_already_shows_changes_no_layout(uow: UowFactory) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(uow, me, items=[DraftItem("t1", {"kind": "task", "title": "Book"})])
    added = await space_cases.add_item(
        uow(), me, sid(made), {"kind": "person", "name": "Tom"}, op_id=uuid4(), now=NOW
    )
    assert added.view.space.layout == made.view.space.layout
    assert str(added.changed[0]) in shown(added)


async def test_a_result_whose_measure_has_no_block_gets_one_for_the_measure(
    uow: UowFactory,
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(
        uow,
        me,
        items=[DraftItem("run", RUN), DraftItem("t1", {"kind": "task", "title": "Rest"})],
        layout={"blocks": [{"block": "list", "version": 1, "kinds": ["task"], "heading": "Tasks"}]},
    )
    measure = next(i.id for i in made.view.items if i.data.kind == "measure")
    raw = {"kind": "result", "measure_id": str(measure), "value": "3100", "on": "2026-12-20"}
    added = await space_cases.add_item(uow(), me, sid(made), raw, op_id=uuid4(), now=NOW)
    assert str(added.changed[0]) in shown(added)
    assert [b["block"] for b in added.view.blocks] == [
        "list",
        "race",
    ]  # one block, over the measure
    again = await space_cases.add_item(
        uow(), me, sid(made), raw | {"on": "2026-12-21"}, op_id=uuid4(), now=NOW
    )
    assert len(again.view.blocks) == 2


async def test_a_full_page_still_takes_the_item_and_says_nothing_shows_it(
    uow: UowFactory,
) -> None:
    me = await person(uow, MEMBER)
    items = [DraftItem(f"m{n}", RUN | {"label": f"Run {n}"}) for n in range(8)]
    blocks = [
        {"block": "trend", "version": 1, "items": [f"m{n}"], "heading": f"R{n}"} for n in range(8)
    ]
    made = await make_space(uow, me, items=items, layout={"blocks": blocks})
    added = await space_cases.add_item(
        uow(), me, sid(made), {"kind": "person", "name": "Tom"}, op_id=uuid4(), now=NOW
    )
    assert len(added.view.blocks) == 8 and str(added.changed[0]) not in shown(added)
    assert added.undo is not None and len(added.view.items) == 9


async def test_undo_of_an_add_keeps_a_page_that_was_changed_since(uow: UowFactory) -> None:
    me = await person(uow, MEMBER)
    space_id = await race_space(uow, me)
    added = await space_cases.add_item(
        uow(), me, space_id, {"kind": "person", "name": "Tom"}, op_id=uuid4(), now=NOW
    )
    layout = added.view.space.layout.model_dump(mode="json")
    layout["blocks"][-1]["heading"] = "Guests"
    await space_cases.change_space(
        uow(),
        me,
        space_id,
        space_cases.SpaceEdit(layout=layout),
        op_id=uuid4(),
        version=None,
        now=NOW,
    )
    assert added.undo is not None
    undone = await space_cases.undo(uow(), me, added.undo.token, now=NOW)
    assert undone is not None and [i.data.kind for i in undone.items] == ["measure"]
    assert [b["heading"] for b in undone.blocks] == ["The 10k", "Guests"]  # their later edit stays


# --- will I make it, and is it over -----------------------------------------------------------

BOOKS_12 = {**BOOKS, "target": "12"}


def reading(*pairs: tuple[str, str]) -> list[DraftItem]:
    """A books measure with a target of 12 and a result on each day given, as (day, value)."""
    return [
        DraftItem("m", BOOKS_12),
        *(
            DraftItem(f"r{n}", {"kind": "result", "measure_id": "m", "value": value, "on": on})
            for n, (on, value) in enumerate(pairs)
        ),
    ]


async def test_a_space_says_whether_it_will_make_it_and_when_it_is_done(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(
        uow,
        me,
        items=reading(("2026-12-10", "2"), ("2026-12-16", "3"), ("2026-12-25", "3")),
        goal_date=date(2027, 1, 20),
    )
    path = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        body = (await browser.get(path)).json()
        # 6 more than the first day's 2, over 18 days: a third a day, 4 to go takes 12 days.
        assert body["pace"] == (
            "At this pace you reach 12 around 9 Jan 2027, 11 days before your date."
        )
        assert body["finish"] is None
        measure = next(i["id"] for i in body["items"] if i["kind"] == "measure")
        done = await browser.send(
            "POST",
            f"{path}/items",
            {
                "op_id": op(),
                "item": {"kind": "result", "measure_id": measure, "value": "5", "on": "2026-12-28"},
            },
        )
        assert done.status_code == 200
        reached = done.json()["space"]
        assert reached["pace"] is None
        assert reached["finish"] == {
            "state": "reached",
            "title": "Target reached, 23 days early",
            "recap": None,
            "ask": False,
            "measure_id": measure,
        }
        # Undo takes the result away, and the pace and the page are as they were.
        undone = await browser.send(
            "POST", "/api/spaces/undo", {"token": done.json()["undo"]["token"]}
        )
        assert undone.json()["space"]["finish"] is None
        assert undone.json()["space"]["pace"] == body["pace"]
        # A new target is just an edit of the measure: the finish goes with it.
        done = await browser.send(
            "POST",
            f"{path}/items",
            {
                "op_id": op(),
                "item": {"kind": "result", "measure_id": measure, "value": "5", "on": "2026-12-28"},
            },
        )
        assert done.json()["space"]["finish"]["state"] == "reached"
        bigger = await browser.send(
            "PATCH",
            f"{path}/items/{measure}",
            {"op_id": op(), "changes": {"target": "30"}},
        )
        assert bigger.status_code == 200
        assert bigger.json()["space"]["finish"] is None


async def test_a_date_that_passed_asks_how_it_went_until_a_note_is_made_and_archive_ends_it(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    made = await make_space(
        uow,
        me,
        title="Spring party",
        items=[
            DraftItem("t1", {"kind": "task", "title": "Book the hall", "done": True}),
            DraftItem("t2", {"kind": "task", "title": "Order the cake"}),
        ],
        goal_date=date(2026, 12, 20),
    )
    path = f"/api/spaces/{sid(made)}"
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)
        body = (await browser.get(path)).json()
        assert body["pace"] is None
        assert body["finish"] == {
            "state": "passed",
            "title": "The date has passed",
            "recap": "1 of 2 tasks done.",
            "ask": True,
            "measure_id": None,
        }
        note = await browser.send(
            "POST",
            f"{path}/items",
            {"op_id": op(), "item": {"kind": "note", "text": "It went well"}},
        )
        asked = note.json()["space"]["finish"]
        assert asked["state"] == "passed" and asked["ask"] is False
        archived = await browser.send("POST", f"{path}/archive", {"op_id": op()})
        assert archived.json()["space"]["finish"] is None  # an archived space asks nothing
        assert archived.json()["space"]["pace"] is None
        restored = await browser.send("POST", f"{path}/restore", {"op_id": op()})
        assert restored.json()["space"]["finish"]["state"] == "passed"


async def test_numbers_free_mode_takes_the_pace_and_recap_from_a_space_that_tracks_the_body(
    empty_database_url: str, uow: UowFactory
) -> None:
    me = await person(uow, MEMBER)
    await gym_cases.give_consent(uow(), me, now=NOW)
    # Health's gates open (an adult at a healthy BMI), so the weight-loss target below may stand.
    await health_cases.save_profile(uow(), me, birth_year=1990, height_cm=Decimal("175"), now=NOW)
    await health_cases.log_sample(uow(), me, SampleKind.WEIGHT, Decimal("78"), now=NOW)
    weight = {
        "kind": "measure",
        "label": "Weight",
        "unit": "number",
        "unit_label": "kg",
        "better": "lower",
        "target": "72",
    }
    items = [
        DraftItem("m", weight),
        *(
            DraftItem("r" + on, {"kind": "result", "measure_id": "m", "value": v, "on": on})
            for on, v in (("2026-12-10", "78"), ("2026-12-16", "77"), ("2026-12-25", "76"))
        ),
    ]
    body = await make_space(
        uow, me, "Lose 8 kg", items, goal_date=date(2027, 1, 20), tracks_body=True
    )
    gone = await make_space(
        uow, me, "Weight, passed", items, goal_date=date(2026, 12, 20), tracks_body=True
    )
    plain = await make_space(uow, me, "Spring run", items, goal_date=date(2027, 1, 20))
    async with running(empty_database_url) as (_, browser, _):
        await browser.login(MEMBER)

        async def seen(space: space_cases.Change) -> dict[str, Any]:
            found: dict[str, Any] = (await browser.get(f"/api/spaces/{sid(space)}")).json()
            return found

        assert (await seen(body))["pace"] is not None
        assert "Lowest 76 kg" in (await seen(gone))["finish"]["recap"]
        await health_cases.save_profile(uow(), me, numbers_free=True, now=NOW)
        assert (await seen(body))["pace"] is None
        hidden = (await seen(gone))["finish"]
        assert hidden["state"] == "passed" and hidden["recap"] is None and hidden["ask"] is True
        # Only a space about the body is held back: the same figures elsewhere are not health data.
        assert (await seen(plain))["pace"] is not None
