"""A budget's limit for a single month (issue 311), against a real Postgres. One test per
acceptance criterion. Made-up figures: a usual overall limit of SGD 600, December at 900."""

from datetime import UTC, date, datetime
from typing import Any

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.agent.tools import ToolContext
from nexus.agent.tools.budgets import _budgets
from nexus.agent.tools.core import NoArgs
from nexus.application import budgets as budget_cases
from nexus.application.budgets import MONTHS_AHEAD
from nexus.application.categories import list_categories
from nexus.application.home import needs_you
from nexus.application.month_outlook import month_outlook
from nexus.domain.errors import InvalidInput, NotFound
from nexus.domain.money import Money
from nexus.infra.db.tables import budget_overrides
from tests.fakes import FakeRates
from tests.integration import test_web_api
from tests.integration.conftest import UowFactory
from tests.integration.test_jobs_budgets import (
    NOON_SGT,
    queued_texts,
    sgd,
    sgt_user,
    spend,
)
from tests.integration.test_web_api import MEMBER, Browser, World, owner_and_invite

pytestmark = pytest.mark.integration

world = test_web_api.world  # the web API tests' app (today is 28 September 2026)

DEC = date(2026, 12, 1)


async def put_budget(owner: Browser, amount: str, category_id: str | None = None) -> None:
    body: dict[str, Any] = {"amount": amount}
    if category_id:
        body["category_id"] = category_id
    assert (await owner.send("PUT", "/api/budgets", body)).status_code == 204


async def limits(owner: Browser, month: str | None = None) -> dict[str, str]:
    params = {"month": month} if month else {}
    response = await owner.get("/api/budgets", params=params)
    assert response.status_code == 200, response.text
    return {b["name"]: b["limit"]["amount"] for b in response.json()}


async def budget_ids(owner: Browser) -> dict[str, str]:
    return {b["name"]: b["id"] for b in (await owner.get("/api/budgets")).json()}


async def set_month(owner: Browser, budget_id: str, month: str, amount: str) -> Any:
    return await owner.send("PUT", f"/api/budgets/{budget_id}/months/{month}", {"amount": amount})


async def test_december_gets_its_own_limit_while_other_months_keep_the_usual_one(
    world: World,
) -> None:
    owner, _ = await owner_and_invite(world)
    await put_budget(owner, "600")
    overall = (await budget_ids(owner))["Overall"]
    assert (await set_month(owner, overall, "2026-12", "900")).status_code == 204

    december = (await owner.get("/api/budgets", params={"month": "2026-12"})).json()[0]
    assert december["limit"]["amount"] == "900.0000" and december["overridden"] is True
    assert december["usual_limit"]["amount"] == "600.0000"
    assert december["override_months"] == ["2026-12-01"]
    for month in ("2026-11", "2027-01", None):  # next month, the one after, and today's (September)
        assert await limits(owner, month) == {"Overall": "600.0000"}, month
    september = (await owner.get("/api/budgets")).json()[0]
    assert september["overridden"] is False and september["usual_limit"] == september["limit"]


async def test_a_category_budget_has_overrides_independent_of_the_overall_budget(
    world: World,
) -> None:
    owner, _ = await owner_and_invite(world)
    food = next(c for c in (await owner.get("/api/categories")).json() if c["name"] == "Dining Out")
    await put_budget(owner, "600")
    await put_budget(owner, "100", food["id"])
    ids = await budget_ids(owner)
    assert (await set_month(owner, ids["Dining Out"], "2026-12", "250")).status_code == 204
    assert await limits(owner, "2026-12") == {"Overall": "600.0000", "Dining Out": "250.0000"}

    assert (await set_month(owner, ids["Overall"], "2026-12", "900")).status_code == 204
    assert (
        await owner.send("DELETE", f"/api/budgets/{ids['Overall']}/months/2026-12")
    ).status_code == 204
    assert await limits(owner, "2026-12") == {"Overall": "600.0000", "Dining Out": "250.0000"}


async def test_changing_the_usual_limit_leaves_a_months_override_alone(world: World) -> None:
    owner, _ = await owner_and_invite(world)
    await put_budget(owner, "600")
    overall = (await budget_ids(owner))["Overall"]
    await set_month(owner, overall, "2026-12", "900")
    await put_budget(owner, "700")
    assert await limits(owner, "2026-12") == {"Overall": "900.0000"}
    assert await limits(owner, "2027-01") == {"Overall": "700.0000"}


async def test_removing_a_months_override_restores_the_usual_limit(world: World) -> None:
    owner, _ = await owner_and_invite(world)
    await put_budget(owner, "600")
    overall = (await budget_ids(owner))["Overall"]
    await set_month(owner, overall, "2026-12", "900")
    assert (await owner.send("DELETE", f"/api/budgets/{overall}/months/2026-12")).status_code == 204
    assert await limits(owner, "2026-12") == {"Overall": "600.0000"}
    budget = (await owner.get("/api/budgets", params={"month": "2026-12"})).json()[0]
    assert budget["overridden"] is False and budget["override_months"] == []
    # Clearing again is harmless.
    assert (await owner.send("DELETE", f"/api/budgets/{overall}/months/2026-12")).status_code == 204
    # A past month keeps the limit it had: clearing one is refused like setting one.
    assert (await owner.send("DELETE", f"/api/budgets/{overall}/months/2026-08")).status_code == 422


async def test_an_override_that_is_zero_negative_or_not_an_amount_is_refused_and_not_saved(
    world: World, engine: AsyncEngine
) -> None:
    owner, _ = await owner_and_invite(world)
    await put_budget(owner, "600")
    overall = (await budget_ids(owner))["Overall"]
    for amount in ("0", "-5", "abc", ""):
        refused = await set_month(owner, overall, "2026-12", amount)
        assert refused.status_code == 422, amount
    for month in ("2026-08", "2027-10", "2026-13", "december"):  # past, too far ahead, not a month
        assert (await set_month(owner, overall, month, "900")).status_code == 422, month
    async with engine.connect() as db:
        assert await db.scalar(select(func.count()).select_from(budget_overrides)) == 0


async def test_an_override_in_another_currency_is_refused_and_not_saved(
    uow: UowFactory, engine: AsyncEngine
) -> None:
    user = await sgt_user(uow)
    budget = await budget_cases.set_budget(uow(), user, None, sgd("600"), now=NOON_SGT)
    for bad in (Money.of("900", "USD"), sgd("0"), sgd("-1")):
        with pytest.raises(InvalidInput):
            await budget_cases.set_override(uow(), user, budget.id, DEC, bad, now=NOON_SGT)
    async with engine.connect() as db:
        assert await db.scalar(select(func.count()).select_from(budget_overrides)) == 0


async def test_the_months_ahead_limit_and_someone_elses_budget(
    world: World, uow: UowFactory
) -> None:
    owner, token = await owner_and_invite(world)
    await put_budget(owner, "600")
    overall = (await budget_ids(owner))["Overall"]
    assert MONTHS_AHEAD == 12
    assert (await set_month(owner, overall, "2027-09", "900")).status_code == 204  # 12 ahead
    assert await limits(owner, "2027-09") == {"Overall": "900.0000"}
    assert (await owner.get("/api/budgets", params={"month": "2027-10"})).status_code == 422

    member = world.browser()
    await member.login(MEMBER, invite=token)
    assert (await set_month(member, overall, "2026-12", "1")).status_code == 404
    assert (
        await member.send("DELETE", f"/api/budgets/{overall}/months/2026-12")
    ).status_code == 404
    assert await limits(owner, "2026-12") == {"Overall": "600.0000"}


async def test_alerts_use_the_months_limit_and_a_sent_threshold_is_not_repeated(
    engine: AsyncEngine, uow: UowFactory
) -> None:
    user = await sgt_user(uow)
    rates = FakeRates()
    food = next(c for c in await list_categories(uow(), user.id) if c.name == "Dining Out")
    budget = await budget_cases.set_budget(uow(), user, food.id, sgd("100"), now=NOON_SGT)
    sept = date(2026, 9, 1)
    await budget_cases.set_override(uow(), user, budget.id, sept, sgd("200"), now=NOON_SGT)

    async def check() -> int:
        return await budget_cases.check_budgets(uow, rates, user, now=NOON_SGT)

    await spend(uow, user.id, "100", NOON_SGT, category_id=food.id)  # 100% of 100, 50% of 200
    assert await check() == 1
    assert await queued_texts(engine) == [
        "You've used 50% of your Dining Out budget for September: 100.00 SGD of 200.00 SGD."
    ]
    assert await check() == 0  # not twice

    # Back to the usual limit: 100% is newly reached, 50% (already sent) is not sent again.
    await budget_cases.clear_override(uow(), user, budget.id, sept, now=NOON_SGT)
    assert await check() == 1
    texts = await queued_texts(engine)
    assert len(texts) == 2 and texts[1].startswith("You've reached your Dining Out budget")
    assert "100.00 SGD of 100.00 SGD" in texts[1]
    assert await check() == 0


async def test_home_and_the_month_outlook_use_the_limit_of_the_month_they_describe(
    uow: UowFactory,
) -> None:
    user = await sgt_user(uow)
    rates = FakeRates()
    budget = await budget_cases.set_budget(uow(), user, None, sgd("100"), now=NOON_SGT)
    await spend(uow, user.id, "85", NOON_SGT)  # 85% of 100, 42% of 200
    items = await needs_you(uow, rates, user, now=NOON_SGT)
    assert any("85%" in i.text and "of 100.00 SGD" in i.text for i in items)

    await budget_cases.set_override(
        uow(), user, budget.id, date(2026, 9, 1), sgd("200"), now=NOON_SGT
    )
    await budget_cases.set_override(uow(), user, budget.id, DEC, sgd("900"), now=NOON_SGT)
    items = await needs_you(uow, rates, user, now=NOON_SGT)
    assert not any("budget" in i.text for i in items)  # 42% is under the mention

    september = await month_outlook(uow, rates, user, now=NOON_SGT)
    assert september.budget_limit == sgd("200") and september.budget_left == sgd("115")
    december = await month_outlook(uow, rates, user, now=NOON_SGT, month="2026-12")
    assert december.budget_limit == sgd("900") and december.budget_left == sgd("900")
    october = await month_outlook(uow, rates, user, now=NOON_SGT, month="2026-10")
    assert october.budget_limit == sgd("100") and october.budget_left == sgd("100")


async def test_deleting_a_budget_removes_its_overrides(
    uow: UowFactory, engine: AsyncEngine
) -> None:
    user = await sgt_user(uow)
    budget = await budget_cases.set_budget(uow(), user, None, sgd("600"), now=NOON_SGT)
    await budget_cases.set_override(uow(), user, budget.id, DEC, sgd("900"), now=NOON_SGT)
    async with engine.connect() as db:
        assert await db.scalar(select(func.count()).select_from(budget_overrides)) == 1
    await budget_cases.remove_budget(uow(), user.id, budget.id)
    async with engine.connect() as db:
        assert await db.scalar(select(func.count()).select_from(budget_overrides)) == 0
    with pytest.raises(NotFound):
        await budget_cases.set_override(uow(), user, budget.id, DEC, sgd("900"), now=NOON_SGT)


async def test_setting_the_same_month_again_replaces_the_override(uow: UowFactory) -> None:
    user = await sgt_user(uow)
    budget = await budget_cases.set_budget(uow(), user, None, sgd("600"), now=NOON_SGT)
    await budget_cases.set_override(uow(), user, budget.id, DEC, sgd("900"), now=NOON_SGT)
    later = datetime(2026, 9, 29, tzinfo=UTC)
    await budget_cases.set_override(
        uow(), user, budget.id, date(2026, 12, 15), sgd("950"), now=later
    )
    async with uow() as tx:
        [only] = await tx.planning.overrides_of(user.id, budget.id)
    assert only.month == DEC and only.limit == sgd("950")
    assert only.created_at == NOON_SGT and only.updated_at == later


async def test_the_chat_budgets_list_shows_the_months_limit_and_says_when_it_is_its_own(
    uow: UowFactory,
) -> None:
    user = await sgt_user(uow)
    budget = await budget_cases.set_budget(uow(), user, None, sgd("600"), now=NOON_SGT)
    ctx = ToolContext(user, uow, NOON_SGT, FakeRates())
    assert (await _budgets(ctx, NoArgs())).text == "Overall: 0.00 SGD of 600.00 SGD this month (0%)"
    await budget_cases.set_override(
        uow(), user, budget.id, date(2026, 9, 1), sgd("900"), now=NOON_SGT
    )
    text = (await _budgets(ctx, NoArgs())).text
    assert text == "Overall: 0.00 SGD of 900.00 SGD this month (0%) (your limit for September)"
