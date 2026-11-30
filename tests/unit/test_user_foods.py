"""The user's own dishes: composition per 100 g scaled to each meal's portion, the narrower
range, the bounds on what is remembered, what counts as a correction, the disclaimer text."""

from datetime import UTC, datetime
from decimal import Decimal as D
from pathlib import Path
from uuid import uuid4

import pytest

from nexus.application import food_entry
from nexus.application.food_entry import FoodRequest, Resolved
from nexus.application.nutrition import ItemInput, build_item
from nexus.application.user_foods import corrected_figures
from nexus.domain.errors import InvalidInput
from nexus.domain.health_texts import ESTIMATE_DISCLAIMER
from nexus.domain.ledger import UserId
from nexus.domain.nutrition import (
    SOURCE_AI,
    SOURCE_USER,
    UNCERTAINTY_USER,
    EstimateKind,
    FoodItem,
    MealSlot,
    Nutrients,
    UserFood,
    check_ai_estimate,
    composition_changed,
    dish_key,
    item_totals,
    make_estimated_item,
    per_100g_of,
)

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 28, 12, tzinfo=UTC)


def dish(usual: str = "350") -> UserFood:
    return UserFood(
        uuid4(),
        UserId(uuid4()),
        "chicken rice",
        (),
        per_100g_of(Nutrients(D(700), D(35), D(90), D(21)), D(usual)),
        D(usual),
        NOW,
    )


def test_the_disclaimer_is_one_sentence_in_python_and_in_the_web_app() -> None:
    web = (ROOT / "web/src/health/estimateNote.ts").read_text(encoding="utf-8")
    assert f'"{ESTIMATE_DISCLAIMER}"' in web


def test_a_dish_is_kept_per_100_g_and_scaled_to_each_portion() -> None:
    d = dish()
    assert d.per_100g.kcal == D("200.000")
    assert d.for_grams(D(350)).kcal == D("700.000")
    assert d.for_grams(D(525)).kcal == D("1050.000")  # a big plate: more grams, same makeup
    assert d.for_grams(D(175)).protein_g == D("17.500")
    with pytest.raises(InvalidInput):
        d.for_grams(D(0))


def test_a_dish_over_900_kcal_per_100_g_is_a_wrong_weight() -> None:
    with pytest.raises(InvalidInput, match="per 100 g"):
        UserFood(
            uuid4(), UserId(uuid4()), "x", (), Nutrients(D(950), D(0), D(0), D(100)), D(10), NOW
        )
    with pytest.raises(InvalidInput):
        per_100g_of(Nutrients(D(1), D(0), D(0), D(0)), D(0))


def test_names_are_matched_in_a_normalised_form() -> None:
    assert dish_key("  Chicken   RICE! ") == "chicken rice"


def test_the_users_own_items_have_the_narrower_range() -> None:
    n = Nutrients(D(600), D(30), D(70), D(20))
    mine = make_estimated_item(n, "350 g", grams=D(350), user=True)
    theirs = make_estimated_item(n, "350 g", grams=D(350))
    assert mine.source_detail == SOURCE_USER and theirs.source_detail == SOURCE_AI
    assert item_totals(mine).low.kcal == D(600) * (1 - UNCERTAINTY_USER)
    assert item_totals(mine).high.kcal < item_totals(theirs).high.kcal


def test_an_item_with_no_food_must_be_an_estimate_or_the_users() -> None:
    n = Nutrients(D(100), D(1), D(20), D(2))
    with pytest.raises(InvalidInput):
        FoodItem(None, D(100), "100 g", n)
    assert FoodItem(None, D(100), "100 g", n, source_detail=SOURCE_USER).food_id is None


def test_a_correction_of_the_kcal_alone_rescales_the_macros() -> None:
    old = Nutrients(D(600), D(30), D(70), D(20))
    got = corrected_figures(old, D(700), None, None, None)
    assert got.kcal == D(700) and got.protein_g == D("35.000")
    only_protein = corrected_figures(old, None, D(40), None, None)
    assert only_protein.protein_g == D(40) and only_protein.kcal == D(4 * 40 + 4 * 70 + 9 * 20)


def test_a_correction_has_to_add_up() -> None:
    old = Nutrients(D(600), D(30), D(70), D(20))
    with pytest.raises(InvalidInput):
        corrected_figures(old, D(5000), None, None, None)
    with pytest.raises(InvalidInput, match="add up"):
        corrected_figures(old, D(700), D(0), D(0), D(0))


def test_a_new_weight_alone_is_not_a_correction_but_new_figures_are() -> None:
    old = make_estimated_item(Nutrients(D(600), D(30), D(70), D(20)), "350 g", grams=D(350))
    rescaled = old.nutrients.scaled(D(525) / D(350))
    shown = Nutrients(D(900), D("45"), D("105"), D(30))  # what the sheet shows, rounded
    assert not composition_changed(old, D(525), shown)
    assert not composition_changed(old, D(525), rescaled)
    assert composition_changed(old, D(350), Nutrients(D(700), D(35), D(80), D(25)))
    assert not composition_changed(old, D(350), Nutrients(D("600.4"), D("30.1"), D(70), D(20)))


def request(**kw: object) -> FoodRequest:
    return FoodRequest("chicken rice", **kw)  # type: ignore[arg-type]


def test_the_portion_of_a_dish_is_the_users_weight_then_the_models_then_the_usual() -> None:
    d = dish()
    assert food_entry.dish_grams(request(grams=D(500)), d) == D(500)
    # The user's weight beats the model's own.
    assert food_entry.dish_grams(request(grams=D(500), est_grams=D(400)), d) == D(500)
    # No weight from the user: the model's grams for this meal (a big plate).
    assert food_entry.dish_grams(request(est_grams=D(450)), d) == D(450)
    assert food_entry.dish_grams(request(grams=D(420), estimated=True), d) == D(420)
    assert food_entry.dish_grams(request(grams=D(420), photo=True), d) == D(420)
    # Nothing about this meal: their usual serving.
    assert food_entry.dish_grams(request(), d) == D(350)
    assert food_entry.dish_grams(request(est_grams=D(99999)), d) == D(350)


def resolved(items: list[FoodItem]) -> Resolved:
    inputs = [
        ItemInput(
            None,
            i.grams,
            i.label,
            i.kind,
            name=i.name,
            estimate=i.nutrients,
            user=i.source_detail == SOURCE_USER,
        )
        for i in items
    ]
    return Resolved(inputs, [None] * len(items), [])


def test_the_reply_says_whose_numbers_and_carries_the_disclaimer_for_estimates() -> None:
    n = Nutrients(D(600), D(30), D(70), D(20))
    ai = make_estimated_item(n, "1 plate", grams=D(350), name="laksa")
    mine = make_estimated_item(n, "350 g", grams=D(350), name="chicken rice", user=True)
    assert build_item(None, resolved([mine]).inputs[0]).source_detail == SOURCE_USER
    text = food_entry.logged_text(resolved([ai]), MealSlot.LUNCH, hidden=False)
    assert text.endswith(ESTIMATE_DISCLAIMER)
    own = food_entry.logged_text(resolved([mine]), MealSlot.LUNCH, hidden=False)
    assert own.endswith("Using your numbers for chicken rice.") and ESTIMATE_DISCLAIMER not in own
    both = food_entry.logged_text(resolved([mine, ai]), MealSlot.LUNCH, hidden=False)
    assert "Using your numbers for chicken rice. " + ESTIMATE_DISCLAIMER in both
    quiet = food_entry.logged_text(resolved([mine, ai]), MealSlot.LUNCH, hidden=True)
    assert not any(ch.isdigit() for ch in quiet) and "Estimates" not in quiet


def test_a_usable_estimate_is_checked_the_same_for_every_source() -> None:
    assert check_ai_estimate(D(600), D(30), D(70), D(20)).kcal == D(600)
    assert food_entry.estimate_from(600, 30, 70, 20) is not None
    assert food_entry.estimate_from(600, 0, 0, 0) is None
    assert food_entry.grams_from(350) == D(350) and food_entry.grams_from(0) is None
    assert EstimateKind.AI_ESTIMATE.value == "ai_estimate"
