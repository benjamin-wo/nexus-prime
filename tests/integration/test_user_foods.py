"""The user's own dishes: a correction is remembered per 100 g with their usual serving, the next
meal of the dish takes this meal's portion, Undo puts the old state back, the Edit sheet's PATCH
and Settings' list work, and numbers-free mode still hides numbers."""

from datetime import timedelta
from decimal import Decimal as D
from typing import Any
from uuid import uuid4

import pytest

from nexus.application import health as health_cases
from nexus.application import nutrition as nutrition_cases
from nexus.application import user_foods as dishes
from nexus.domain.errors import Conflict, ConsentRequired, InvalidInput
from nexus.domain.health_texts import ESTIMATE_DISCLAIMER
from nexus.domain.ledger import UserId
from nexus.domain.nutrition import Nutrients, UserFood
from tests.fakes import NOW, call, say, scripted
from tests.integration import test_web_api
from tests.integration.conftest import UowFactory
from tests.integration.test_agent import build, only
from tests.integration.test_food_tools import agree, run_ctx
from tests.integration.test_nutrition import stocked
from tests.integration.test_web_api import OWNER, World

pytestmark = pytest.mark.integration

world = test_web_api.world

CHICKEN_RICE: dict[str, Any] = {
    "food": "chicken rice",
    "portion": "1 plate",
    "est_kcal": 607,
    "est_protein_g": 30,
    "est_carbs_g": 80,
    "est_fat_g": 18,
    "est_grams": 350,
}


@pytest.fixture(autouse=True)
async def foods(uow: UowFactory) -> None:
    await stocked(uow)


async def today(uow: UowFactory, user: UserId) -> list[Any]:
    return await nutrition_cases.meals(uow(), user, day=NOW.date(), now=NOW)


async def logged_and_corrected(uow: UowFactory, user: UserId) -> Any:
    await run_ctx(uow, user, "log_food", foods=[CHICKEN_RICE], meal="lunch")
    return await run_ctx(uow, user, "correct_food", kcal="700")


async def test_a_correction_updates_the_item_and_remembers_the_dish_per_100_g(
    uow: UowFactory, alice: UserId
) -> None:
    await agree(uow, alice)
    fixed = await logged_and_corrected(uow, alice)
    assert fixed.error is None and "Updated chicken rice" in fixed.text
    assert "next time" in fixed.text and fixed.buttons[0][0][1].startswith("food:fix-undo:")
    (meal,) = await today(uow, alice)
    item = meal.items[0]
    assert item.source_detail == "user" and item.food_id is None and item.grams == D(350)
    assert item.nutrients.kcal == D("700.000")
    (dish,) = await dishes.list_dishes(uow(), alice)
    assert dish.name == "chicken rice" and dish.usual_grams == D(350)
    assert dish.per_100g.kcal == D("200.000")  # 700 kcal over 350 g, per 100 g


async def test_the_next_meal_of_the_dish_uses_their_numbers_scaled_to_that_portion(
    uow: UowFactory, alice: UserId
) -> None:
    await agree(uow, alice)
    await logged_and_corrected(uow, alice)
    # The model's own figures (here 607 kcal) are not used again; "a big plate" is more grams.
    big = await run_ctx(
        uow, alice, "log_food", foods=[{**CHICKEN_RICE, "portion": "a big plate", "est_grams": 525}]
    )
    assert "Using your numbers for chicken rice." in big.text
    assert ESTIMATE_DISCLAIMER not in big.text
    again = await run_ctx(uow, alice, "log_food", foods=[{**CHICKEN_RICE, "est_grams": None}])
    assert "Using your numbers" in again.text
    by_grams = {m.items[0].grams: m.items[0] for m in await today(uow, alice)}
    assert by_grams[D(525)].nutrients.kcal == D("1050.000")  # same per-100g, 1.5x the portion
    assert by_grams[D(350)].source_detail == "user"
    # The weight the user says wins over the model's.
    await run_ctx(
        uow, alice, "log_food", foods=[{**CHICKEN_RICE, "grams": "100", "est_grams": 525}]
    )
    assert any(
        m.items[0].grams == D(100) and m.items[0].nutrients.kcal == D("200.000")
        for m in await today(uow, alice)
    )


async def test_the_users_dish_is_matched_by_its_normalised_name_not_a_part_of_it(
    uow: UowFactory, alice: UserId
) -> None:
    await agree(uow, alice)
    await logged_and_corrected(uow, alice)
    other = await run_ctx(
        uow, alice, "log_food", foods=[{**CHICKEN_RICE, "food": "Chicken  RICE!"}]
    )
    assert "Using your numbers" in other.text
    plain = await run_ctx(uow, alice, "log_food", foods=[{**CHICKEN_RICE, "food": "rice"}])
    assert ESTIMATE_DISCLAIMER in plain.text  # "rice" is not their dish: the model's estimate


async def test_undo_restores_the_item_and_the_previous_dish(uow: UowFactory, alice: UserId) -> None:
    await agree(uow, alice)
    first = await logged_and_corrected(uow, alice)
    agent = build(uow, scripted(call("correct_food", kcal="800"), say("ok")))
    await run_ctx(uow, alice, "log_food", foods=[CHICKEN_RICE], meal="dinner")
    second = await run_ctx(uow, alice, "correct_food", kcal="900")
    (dish,) = await dishes.list_dishes(uow(), alice)
    assert dish.per_100g.kcal == D("900") / D(350) * 100 or dish.per_100g.kcal > D(200)
    pressed = only(await agent.press(alice, second.buttons[0][0][1]))
    assert pressed.text == "Put it back as it was."
    (dish,) = await dishes.list_dishes(uow(), alice)
    assert dish.per_100g.kcal == D("200.000")  # the dish the first correction made
    assert "too old" in only(await agent.press(alice, second.buttons[0][0][1])).text
    # Undo of the first correction: the dish was new, so it is deleted; the item is the model's.
    only(await agent.press(alice, first.buttons[0][0][1]))
    assert await dishes.list_dishes(uow(), alice) == []
    lunch = next(m for m in await today(uow, alice) if m.meal.value == "lunch")
    assert lunch.items[0].source_detail == "ai_estimate"
    assert lunch.items[0].nutrients.kcal == D("607.000")


async def test_an_old_or_another_users_undo_does_nothing(
    uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    await agree(uow, alice)
    fixed = await logged_and_corrected(uow, alice)
    token = fixed.buttons[0][0][1].removeprefix("food:fix-undo:")
    assert not await dishes.undo_correction(uow(), bob, token, now=NOW)
    assert not await dishes.undo_correction(uow(), alice, token, now=NOW + timedelta(minutes=31))
    assert len(await dishes.list_dishes(uow(), alice)) == 1


async def test_a_weight_alone_rescales_the_item_without_changing_the_dish(
    uow: UowFactory, alice: UserId
) -> None:
    await agree(uow, alice)
    await run_ctx(uow, alice, "log_food", foods=[CHICKEN_RICE], meal="lunch")
    done = await run_ctx(uow, alice, "correct_food", grams="700")
    assert done.error is None
    (meal,) = await today(uow, alice)
    assert meal.items[0].grams == D(700) and meal.items[0].nutrients.kcal == D("1214.000")
    assert await dishes.list_dishes(uow(), alice) == []


async def test_a_correction_that_does_not_add_up_or_has_no_meal_is_refused(
    uow: UowFactory, alice: UserId
) -> None:
    await agree(uow, alice)
    none = await run_ctx(uow, alice, "correct_food", kcal="700")
    assert none.error == "NotFound"
    await run_ctx(uow, alice, "log_food", foods=[CHICKEN_RICE], meal="lunch")
    bad = await run_ctx(
        uow, alice, "correct_food", kcal="700", protein_g="0", carbs_g="0", fat_g="0"
    )
    assert bad.error == "InvalidInput" and "add up" in bad.text
    assert (await run_ctx(uow, alice, "correct_food")).error == "InvalidInput"
    assert await dishes.list_dishes(uow(), alice) == []


async def test_numbers_free_mode_still_hides_numbers(uow: UowFactory, alice: UserId) -> None:
    await agree(uow, alice)
    await logged_and_corrected(uow, alice)
    await health_cases.save_profile(uow(), alice, numbers_free=True, now=NOW)
    again = await run_ctx(uow, alice, "log_food", foods=[CHICKEN_RICE])
    assert not any(ch.isdigit() for ch in again.text) and "Estimates" not in again.text
    fixed = await run_ctx(uow, alice, "correct_food", kcal="650")
    assert fixed.error is None and not any(ch.isdigit() for ch in fixed.text)


async def test_the_edit_sheet_patch_remembers_a_corrected_dish_but_not_a_new_weight(
    world: World,
) -> None:
    owner = world.browser()
    await owner.login(OWNER)
    await owner.send("POST", "/api/health/consent")
    made = await owner.send(
        "POST",
        "/api/health/meals",
        {
            "meal": "lunch",
            "items": [
                {
                    "food_id": None,
                    "name": "laksa",
                    "grams": "400",
                    "label": "1 bowl",
                    "estimate": {"kcal": "600", "protein_g": "25", "carbs_g": "70", "fat_g": "25"},
                }
            ],
        },
    )
    assert made.status_code == 201, made.json()
    meal = made.json()
    item = meal["items"][0]
    assert item["source_detail"] == "ai_estimate"

    current = {"id": item["id"]}  # an edit gives its items new ids

    def patch(grams: str, kcal: str, protein: str, carbs: str, fat: str) -> dict[str, Any]:
        return {
            "items": [
                {
                    "id": current["id"],
                    "food_id": None,
                    "name": "laksa",
                    "grams": grams,
                    "estimate": {
                        "kcal": kcal,
                        "protein_g": protein,
                        "carbs_g": carbs,
                        "fat_g": fat,
                    },
                }
            ]
        }

    # A new weight alone (the sheet rescales the figures, rounded): not a correction.
    resized = await owner.send(
        "PATCH", f"/api/health/meals/{meal['id']}", patch("200", "300", "12.5", "35", "12.5")
    )
    assert resized.status_code == 200, resized.json()
    assert resized.json()["items"][0]["source_detail"] == "ai_estimate"
    current["id"] = resized.json()["items"][0]["id"]
    assert (await owner.get("/api/health/user-foods")).json() == []

    # Changed figures: the user's own, and the dish is kept per 100 g with this weight as usual.
    fixed = await owner.send(
        "PATCH", f"/api/health/meals/{meal['id']}", patch("200", "500", "20", "60", "20")
    )
    assert fixed.status_code == 200, fixed.json()
    assert fixed.json()["items"][0]["source_detail"] == "user"
    current["id"] = fixed.json()["items"][0]["id"]
    (dish,) = (await owner.get("/api/health/user-foods")).json()
    assert (
        dish["name"] == "laksa" and dish["kcal_per_100g"] == "250" and dish["usual_grams"] == "200"
    )

    # The bounds are the model's: a figure that doesn't add up is refused.
    refused = await owner.send(
        "PATCH", f"/api/health/meals/{meal['id']}", patch("200", "500", "0", "0", "0")
    )
    assert refused.status_code == 422
    # Its own figures kept when only the weight changes again.
    again = await owner.send(
        "PATCH", f"/api/health/meals/{meal['id']}", patch("400", "1000", "40", "120", "40")
    )
    assert again.json()["items"][0]["source_detail"] == "user"

    # Settings: list, delete, put back.
    gone = await owner.send("DELETE", f"/api/health/user-foods/{dish['id']}")
    assert gone.status_code == 204
    assert (await owner.get("/api/health/user-foods")).json() == []
    assert (await owner.send("DELETE", f"/api/health/user-foods/{dish['id']}")).status_code == 404
    back = await owner.send(
        "POST",
        "/api/health/user-foods",
        {
            "name": dish["name"],
            "aliases": [],
            "kcal_per_100g": dish["kcal_per_100g"],
            "protein_g_per_100g": dish["protein_g_per_100g"],
            "carbs_g_per_100g": dish["carbs_g_per_100g"],
            "fat_g_per_100g": dish["fat_g_per_100g"],
            "usual_grams": dish["usual_grams"],
        },
    )
    assert back.status_code == 201, back.json()
    assert len((await owner.get("/api/health/user-foods")).json()) == 1
    assert (await owner.get("/api/health/user-foods")).json()[0]["name"] == "laksa"


async def test_one_users_dishes_are_not_another_users(
    uow: UowFactory, alice: UserId, bob: UserId
) -> None:
    await agree(uow, alice)
    await agree(uow, bob)
    await logged_and_corrected(uow, alice)
    assert len(await dishes.list_dishes(uow(), alice)) == 1
    assert await dishes.list_dishes(uow(), bob) == []
    mine = (await dishes.list_dishes(uow(), alice))[0]
    from nexus.domain.errors import NotFound

    with pytest.raises(NotFound):
        await dishes.delete_dish(uow(), bob, mine.id)
    text = (await run_ctx(uow, bob, "log_food", foods=[CHICKEN_RICE])).text
    assert ESTIMATE_DISCLAIMER in text


async def test_a_first_weight_with_macros_does_not_multiply_the_other_figures(
    uow: UowFactory, alice: UserId
) -> None:
    await agree(uow, alice)
    await run_ctx(uow, alice, "log_food", foods=[{**CHICKEN_RICE, "est_grams": None}])
    assert (await today(uow, alice))[0].items[0].grams == D(1)  # nobody said what it weighed
    fixed = await run_ctx(uow, alice, "correct_food", grams="400", protein_g="40")
    assert fixed.error is None, fixed.text
    item = (await today(uow, alice))[0].items[0]
    assert item.grams == D(400)
    assert (item.nutrients.protein_g, item.nutrients.carbs_g, item.nutrients.fat_g) == (40, 80, 18)
    assert item.nutrients.kcal == 4 * 40 + 4 * 80 + 9 * 18


async def test_undo_forgets_a_new_dish_whose_name_was_another_dishs_alias(
    uow: UowFactory, alice: UserId
) -> None:
    await agree(uow, alice)
    usual = UserFood(
        uuid4(),
        alice,
        "hainanese rice",
        ("chicken rice",),
        Nutrients(D(160), D(8), D(20), D(5)),
        D(300),
        NOW,
    )
    await dishes.restore_dish(uow(), alice, usual)
    fixed = await logged_and_corrected(uow, alice)
    assert [d.name for d in await dishes.list_dishes(uow(), alice)] == [
        "chicken rice",
        "hainanese rice",
    ]
    assert [d.aliases for d in await dishes.list_dishes(uow(), alice)] == [(), ("chicken rice",)]
    agent = build(uow, scripted())
    only(await agent.press(alice, fixed.buttons[0][0][1]))
    (left,) = await dishes.list_dishes(uow(), alice)
    assert (left.name, left.per_100g.kcal) == ("hainanese rice", D(160))


async def test_putting_a_dish_back_checks_its_figures_and_keeps_a_newer_one(
    uow: UowFactory, alice: UserId
) -> None:
    def dish(kcal: str, protein: str, carbs: str, fat: str) -> UserFood:
        figures = Nutrients(D(kcal), D(protein), D(carbs), D(fat))
        return UserFood(uuid4(), alice, "laksa", (), figures, D(200), NOW)

    with pytest.raises(ConsentRequired):  # Health is off: nothing is written
        await dishes.restore_dish(uow(), alice, dish("250", "10", "30", "10"))
    await agree(uow, alice)
    for wrong in (
        dish("1", "5000", "0", "0"),
        dish("500", "60", "60", "2"),
        dish("90", "1", "1", "1"),
    ):
        with pytest.raises(InvalidInput):
            await dishes.restore_dish(uow(), alice, wrong)
    assert await dishes.list_dishes(uow(), alice) == []
    # Small figures shown rounded (a tea of 1.6 kcal: 0.14 g protein, 0.26 g carbs) still go back.
    await dishes.restore_dish(uow(), alice, dish("2", "0.1", "0.3", "0"))
    with pytest.raises(Conflict):
        await dishes.restore_dish(uow(), alice, dish("250", "10", "30", "10"))
    (kept,) = await dishes.list_dishes(uow(), alice)
    assert kept.per_100g.kcal == D(2)


async def test_a_weight_that_makes_one_food_impossibly_big_is_refused(
    uow: UowFactory, alice: UserId
) -> None:
    await agree(uow, alice)
    await run_ctx(uow, alice, "log_food", foods=[CHICKEN_RICE])
    refused = await run_ctx(uow, alice, "correct_food", grams="3500")  # ten plates
    assert refused.error is not None and "check the grams" in refused.text
    assert (await today(uow, alice))[0].items[0].grams == D(350)
