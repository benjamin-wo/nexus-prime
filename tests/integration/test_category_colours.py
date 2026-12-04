"""Each category keeps one colour on every screen: GET /api/categories/colours ranks the
user's categories by what they spent over the last 90 days."""

from typing import Any

import pytest

from tests.integration import test_web_api
from tests.integration.test_web_api import MEMBER, OWNER, Browser, World, owner_and_invite, spend

pytestmark = pytest.mark.integration

world = test_web_api.world  # the web API tests' app, as a fixture here too

# The fixture clock reads 2026-09-28, so the 90 days run from 2026-07-01 to that day.
FIRST_DAY, LAST_DAY, JUST_BEFORE = "2026-07-01", "2026-09-28", "2026-06-30"


async def category(browser: Browser, name: str) -> str:
    found = (await browser.get("/api/categories")).json()
    return str(next(c["id"] for c in found if c["name"] == name))


async def spend_on(browser: Browser, name: str, amount: str, day: str = LAST_DAY) -> None:
    await spend(browser, amount, "SGD", day, category_id=await category(browser, name))


async def colours(browser: Browser) -> dict[str, int]:
    response = await browser.get("/api/categories/colours")
    assert response.status_code == 200, response.text
    found: dict[str, int] = response.json()
    return found


async def test_the_four_biggest_categories_take_the_colours_in_order(world: World) -> None:
    owner = world.browser()
    await owner.login(OWNER)
    await spend_on(owner, "Groceries", "50")
    await spend_on(owner, "Dining Out", "200")
    await spend_on(owner, "Transport", "20")
    await spend_on(owner, "Health", "120")
    await spend_on(owner, "Shopping", "5")  # fifth: the stone, so left out

    assert await colours(owner) == {"Dining Out": 1, "Health": 2, "Groceries": 3, "Transport": 4}


async def test_categories_with_no_spending_have_no_colour(world: World) -> None:
    owner = world.browser()
    await owner.login(OWNER)
    assert await colours(owner) == {}
    await spend_on(owner, "Groceries", "10")
    assert await colours(owner) == {"Groceries": 1}


async def test_equal_totals_go_by_name_ignoring_case(world: World) -> None:
    owner = world.browser()
    await owner.login(OWNER)
    made = await owner.send("POST", "/api/categories", {"name": "apples"})
    assert made.status_code == 201
    for name in ("Transport", "Groceries", "apples", "Health"):
        await spend_on(owner, name, "30")
    await spend_on(owner, "Dining Out", "30")

    assert await colours(owner) == {"apples": 1, "Dining Out": 2, "Groceries": 3, "Health": 4}


async def test_only_the_last_90_days_count(world: World) -> None:
    owner = world.browser()
    await owner.login(OWNER)
    await spend_on(owner, "Travel", "900", JUST_BEFORE)  # one day too old
    await spend_on(owner, "Groceries", "10", FIRST_DAY)  # the oldest day that counts
    await spend_on(owner, "Transport", "5", "2026-09-29")  # tomorrow: not spent yet
    assert await colours(owner) == {"Groceries": 1}

    await spend_on(owner, "Travel", "30", FIRST_DAY)
    assert await colours(owner) == {"Travel": 1, "Groceries": 2}


async def test_transfers_income_and_deleted_entries_are_not_spending(world: World) -> None:
    owner = world.browser()
    await owner.login(OWNER)
    savings = await owner.send("POST", "/api/wallets", {"name": "Savings", "kind": "savings"})
    assert savings.status_code == 201, savings.text
    moved = await owner.send(
        "POST",
        "/api/moves",
        {"amount": "5000", "to_wallet_id": savings.json()["id"], "occurred_at": LAST_DAY},
    )
    assert moved.status_code == 201, moved.text
    income = await owner.send(
        "POST",
        "/api/transactions",
        {
            "direction": "in",
            "amount": "3000",
            "currency": "SGD",
            "date": LAST_DAY,
            "category_id": await category(owner, "Income"),
        },
    )
    assert income.status_code == 201, income.text
    gone: Any = await spend(
        owner, "700", "SGD", LAST_DAY, category_id=await category(owner, "Shopping")
    )
    assert (await owner.send("DELETE", f"/api/transactions/{gone['id']}")).status_code < 300
    await spend_on(owner, "Groceries", "10")

    assert await colours(owner) == {"Groceries": 1}


async def test_a_spend_with_no_category_counts_as_other(world: World) -> None:
    owner = world.browser()
    await owner.login(OWNER)
    await spend(owner, "999", "SGD", LAST_DAY)  # no category: it lands in Other
    await spend_on(owner, "Groceries", "10")
    assert await colours(owner) == {"Other": 1, "Groceries": 2}


async def test_colours_are_the_users_own_and_need_a_login(world: World) -> None:
    owner, invite = await owner_and_invite(world)
    member = world.browser()
    assert (await member.login(MEMBER, invite=invite)).status_code == 200
    await spend_on(owner, "Dining Out", "100")
    await spend_on(member, "Health", "40")

    assert await colours(owner) == {"Dining Out": 1}
    assert await colours(member) == {"Health": 1}
    assert (await world.browser().get("/api/categories/colours")).status_code == 401
