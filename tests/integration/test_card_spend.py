"""Spending per card: all cards at once (the application function and ``GET /api/wallets/spend``)
and chat's ``query_ledger`` by card. Both must agree with ``spend_with``, the figure behind each
card on one wallet's endpoint, to the cent. Names, digits and amounts are all made up."""

from datetime import UTC, date, datetime
from typing import Any

import pytest

from nexus.agent.tools import ToolContext, build_tools, run_tool
from nexus.application.card_spend import spend_by_wallet
from nexus.application.splits import settle_iou, split_bill
from nexus.application.transactions import NewTransaction, delete_transaction, log_transaction
from nexus.application.users import get_user, set_track_cards
from nexus.application.wallets import add_wallet, spend_with
from nexus.domain.ledger import Direction, ShareRequest, TransactionStatus, User, UserId, Wallet
from nexus.domain.money import Money
from tests.fakes import NOW, FakeRates
from tests.integration import test_web_api
from tests.integration.conftest import UowFactory
from tests.integration.test_paid_with import add_card, cards, put_on
from tests.integration.test_web_api import OWNER, World

pytestmark = pytest.mark.integration

world = test_web_api.world  # the web API tests' app, as a fixture here too

START = datetime(2026, 9, 1, tzinfo=UTC)
END = datetime(2026, 10, 1, tzinfo=UTC)

# 1.01 USD is 1.515 SGD at this rate: 1.52 on its own, but 3.03 for two on one day, which is
# how the Money page adds a card up (per day and currency), so a figure that converts each
# expense alone would be a cent out.
RATES = FakeRates({("USD", "SGD"): {date(2026, 9, 1): "1.5"}})


def at(day: int, hour: int = 4) -> datetime:
    return datetime(2026, 9, day, hour, tzinfo=UTC)


async def put(
    uow: UowFactory,
    user: UserId,
    amount: str,
    day: int,
    wallet: Wallet | None = None,
    currency: str = "SGD",
    **extra: Any,
) -> Any:
    return await log_transaction(
        uow(),
        user,
        NewTransaction(
            Direction.OUT,
            Money.of(amount, currency),
            at(day),
            counterparty=extra.pop("counterparty", "Kopi Corner"),
            paid_with_wallet_id=wallet.id if wallet else None,
            **extra,
        ),
    )


async def a_busy_month(uow: UowFactory, alice: UserId) -> dict[str, Wallet]:
    """Two cards and the usual wallets, with September spending that has every awkward case:
    a split a friend repaid, two foreign amounts on one day, one with no rate, one with no card
    noted, and what never counts (pending, deleted, another month)."""
    found = await cards(uow, alice)
    citi, dbs, main = found["Citi PremierMiles"], found["DBS Altitude"], found["Main account"]
    await put(uow, alice, "10.00", 27, citi)
    bill = await put(uow, alice, "40.00", 26, citi, counterparty="Dinner")
    await split_bill(uow(), alice, bill.id, [ShareRequest("Ann")])
    await settle_iou(uow(), alice, "Ann", Money.of("20.00", "SGD"), at(27))
    await put(uow, alice, "1.01", 25, citi, "USD")
    await put(uow, alice, "1.01", 25, citi, "USD")
    await put(uow, alice, "5000", 24, citi, "JPY")  # no rate: reported, not guessed
    await put(uow, alice, "99.00", 23, dbs)
    await put(uow, alice, "15.00", 22, main)
    await put(uow, alice, "98.00", 21)  # no card noted
    await put(uow, alice, "2.00", 21, currency="USD")
    await put(uow, alice, "40.00", 20, citi, status=TransactionStatus.PENDING)
    gone = await put(uow, alice, "41.00", 20, citi)
    await delete_transaction(uow(), alice, gone.id)
    await log_transaction(
        uow(),
        alice,
        NewTransaction(
            Direction.OUT, Money.of("7.00", "SGD"), datetime(2026, 8, 31, 4, tzinfo=UTC),
            paid_with_wallet_id=citi.id,
        ),
    )  # fmt: skip
    return found


async def test_all_cards_equal_each_cards_own_figure(
    uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    found = await a_busy_month(uow, alice)
    # Someone else's spending, on a card of their own and with none noted, is never included.
    await set_track_cards(uow(), bob, True)
    theirs = await add_wallet(uow(), bob, "Bob card", "card")
    await put(uow, bob, "500.00", 22, theirs)
    await put(uow, bob, "77.00", 22)

    user = await get_user(uow(), alice)
    everything = await spend_by_wallet(uow(), RATES, user, START, END)

    assert [c.wallet.name for c in everything.cards] == [
        "DBS Altitude", "Citi PremierMiles", "Main account",
    ]  # fmt: skip  # largest first; Cash and the idle ones have nothing to show
    for card in everything.cards:
        own = await spend_with(uow(), RATES, user, card.wallet.id, START, END)
        assert card.spend == own, card.wallet.name
    by_name = {c.wallet.name: c.spend for c in everything.cards}
    citi = by_name["Citi PremierMiles"]
    # 10 + 40 as charged (the friend's 20 is not taken off) + 2 x 1.01 USD at 1.5, added per day
    assert citi.total == Money.of("53.03", "SGD") and citi.count == 4
    assert citi.unconverted == [Money.of("5000", "JPY")]
    assert by_name["DBS Altitude"].total == Money.of("99.00", "SGD")
    assert everything.no_card.total == Money.of("101.00", "SGD") and everything.no_card.count == 2
    assert theirs.id not in {c.wallet.id for c in everything.cards}
    assert found["Cash"].id not in {c.wallet.id for c in everything.cards}

    quiet = await spend_by_wallet(
        uow(), RATES, user, datetime(2026, 7, 1, tzinfo=UTC), datetime(2026, 8, 1, tzinfo=UTC)
    )
    assert quiet.cards == [] and quiet.no_card.count == 0 and quiet.no_card.unconverted == []


async def test_the_all_cards_route_gives_the_figures_of_each_wallets_route(world: World) -> None:
    owner = world.browser()
    await owner.login(OWNER)
    citi = await add_card(owner, "Citi PremierMiles")
    dbs = await add_card(owner, "DBS Altitude")
    await put_on(owner, "10", "2026-09-27", paid_with_wallet_id=citi["id"])
    await put_on(owner, "20", "2026-09-25", "USD", paid_with_wallet_id=citi["id"])  # 25.81
    await put_on(owner, "5000", "2026-09-25", "JPY", paid_with_wallet_id=citi["id"])  # no rate
    await put_on(owner, "99", "2026-09-26", paid_with_wallet_id=dbs["id"])
    await put_on(owner, "98", "2026-09-26")  # no card noted
    await put_on(owner, "7", "2026-08-31", paid_with_wallet_id=citi["id"])  # another month

    found = await owner.get("/api/wallets/spend")  # this month by default
    assert found.status_code == 200, found.text
    body = found.json()
    assert body["month"] == "2026-09"
    assert [w["wallet_id"] for w in body["wallets"]] == [dbs["id"], citi["id"]]
    for entry in body["wallets"]:
        one = (await owner.get(f"/api/wallets/{entry['wallet_id']}/spend")).json()
        assert (entry["total"], entry["count"]) == (one["total"], one["count"])
    assert body["wallets"][1]["total"] == {"amount": "35.8100", "currency": "SGD"}
    assert body["wallets"][1]["unconverted"] == [{"amount": "5000.0000", "currency": "JPY"}]
    assert body["wallets"][0]["unconverted"] == []
    assert body["no_card"] == {
        "total": {"amount": "98.0000", "currency": "SGD"}, "count": 1, "unconverted": [],
    }  # fmt: skip

    august = (await owner.get("/api/wallets/spend", params={"month": "2026-08"})).json()
    assert august["month"] == "2026-08"
    assert [(w["wallet_id"], w["count"]) for w in august["wallets"]] == [(citi["id"], 1)]
    assert august["no_card"]["count"] == 0
    for bad in ("2026-10", "2026-13", "september", "2026-9", "2026-09-01"):
        assert (await owner.get("/api/wallets/spend", params={"month": bad})).status_code == 422
    assert (await world.browser().get("/api/wallets/spend")).status_code == 401


async def test_the_all_cards_route_is_for_the_signed_in_user_only(world: World) -> None:
    owner = world.browser()
    await owner.login(OWNER)
    invite = (await owner.send("POST", "/api/invites")).json()["url"].rsplit("/", 1)[-1]
    member = world.browser()
    await member.login(test_web_api.MEMBER, invite=invite)
    theirs = await add_card(owner, "Owner card")
    await put_on(owner, "50", "2026-09-26", paid_with_wallet_id=theirs["id"])
    await put_on(owner, "9", "2026-09-26")
    mine = await add_card(member, "Member card")
    await put_on(member, "3", "2026-09-26", paid_with_wallet_id=mine["id"])

    seen = (await member.get("/api/wallets/spend")).json()
    assert [w["wallet_id"] for w in seen["wallets"]] == [mine["id"]]
    assert seen["wallets"][0]["total"]["amount"] == "3.0000"
    assert seen["no_card"]["count"] == 0  # the owner's none-noted expense isn't theirs


# --- chat ----------------------------------------------------------------------------


async def ask(uow: UowFactory, user: User, args: dict[str, Any]) -> str:
    ctx = ToolContext(user, uow, NOW, RATES)
    return (await run_tool(build_tools(lambda _: "")["query_ledger"], ctx, args)).text


async def test_chat_by_card_agrees_with_the_money_page_to_the_cent(
    uow: UowFactory, alice: UserId
) -> None:
    await a_busy_month(uow, alice)
    user = await get_user(uow(), alice)
    page = await spend_by_wallet(uow(), RATES, user, START, END)

    grouped = await ask(uow, user, {"group_by": "card"})
    assert "as charged to the card" in grouped and "what friends paid back" in grouped
    assert "By card:" in grouped
    for card in page.cards:
        assert f"  {card.wallet.name}: {card.spend.total} ({card.spend.count})" in grouped
    assert f"  No card noted: {page.no_card.total} ({page.no_card.count})" in grouped
    # Citi is 53.03 SGD (4), not 53.04: the two USD amounts are added up before converting.
    assert "  Citi PremierMiles: 53.03 SGD (4)" in grouped
    lines = grouped.splitlines()
    ranked = [ln.split(":")[0].strip() for ln in lines[lines.index("By card:") + 1 :]]
    assert ranked == ["No card noted", "DBS Altitude", "Citi PremierMiles", "Main account"]
    assert "Spent, in SGD" in grouped and "268.03 SGD over 8" in grouped  # 101 + 99 + 53.03 + 15
    assert "no exchange rate" in grouped and "JPY" in grouped

    citi = next(c for c in page.cards if c.wallet.name == "Citi PremierMiles")
    one = await ask(uow, user, {"paid_with": "citi"})
    assert f"{citi.spend.total} over {citi.spend.count} transactions" in one
    assert "53.03 SGD over 4 transactions" in one and "as charged to the card" in one
    by_digits = await ask(uow, user, {"paid_with": "4321"})
    assert "53.03 SGD over 4 transactions" in by_digits
    assert "53.03 SGD (4)" in await ask(uow, user, {"paid_with": "citi", "group_by": "card"})
    last = await ask(uow, user, {"paid_with": "citi", "group_by": "category"})
    assert "By category:" in last and "53.03 SGD over 4 transactions" in last

    none = await ask(uow, user, {"paid_with": "none"})
    assert f"{page.no_card.total} over {page.no_card.count} transactions" in none
    assert "101.00 SGD over 2 transactions" in none

    before = await ask(
        uow, user, {"paid_with": "citi", "start_date": "2026-09-01", "compare_previous": True}
    )  # the month before is August's 7.00
    assert "Period before, 2026-08-04 to 2026-08-31: 7.00 SGD over 1 transaction" in before


async def test_other_questions_still_take_off_what_friends_paid_back(
    uow: UowFactory, alice: UserId
) -> None:
    await a_busy_month(uow, alice)
    user = await get_user(uow(), alice)
    plain = await ask(uow, user, {})
    # Net: the 40.00 dinner counts as 20.00 and each USD amount is converted alone (1.52).
    assert "248.04 SGD over 8 transactions" in plain
    assert "as charged" not in plain
    by_category = await ask(uow, user, {"group_by": "category"})
    assert "248.04 SGD" in by_category and "By category:" in by_category


async def test_card_questions_are_refused_or_explained_when_they_cannot_be_answered(
    uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    await cards(uow, alice)
    await add_wallet(uow(), alice, "Citi Rewards", "card")
    user = await get_user(uow(), alice)

    wrong = await ask(uow, user, {"paid_with": "dbs", "direction": "in"})
    assert wrong.startswith("Error:") and "money out" in wrong
    assert (await ask(uow, user, {"group_by": "card", "direction": "move"})).startswith("Error:")
    assert "No card called 'amex'" in await ask(uow, user, {"paid_with": "amex"})
    assert "could be" in await ask(uow, user, {"paid_with": "citi"})  # two Citi cards

    # Without card tracking there is nothing to group by: say so, and where to turn it on.
    simple = await get_user(uow(), bob)
    assert not simple.track_cards
    for args in ({"paid_with": "citi"}, {"group_by": "card"}):
        text = await ask(uow, simple, args)
        assert "isn't tracking which card paid" in text
        assert "Settings, under Preferences" in text and "Track which card paid" in text
        assert "Spent" not in text and "0.00" not in text
