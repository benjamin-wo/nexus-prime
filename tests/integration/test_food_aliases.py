"""Everyday names resolve to one plain food through ``food_entry.resolve``; dishes still ask."""

from decimal import Decimal as D

import pytest

from nexus.application import food_entry
from nexus.application.food_entry import FoodRequest, NeedsAnswer
from nexus.domain.ledger import UserId
from tests.integration.conftest import UowFactory
from tests.integration.test_nutrition import stocked

pytestmark = pytest.mark.integration

EVERYDAY = {
    "egg": "usda:173424",
    "toast": "usda:174925",
    "banana": "usda:173944",
    "rice": "usda:168878",
    "chicken breast": "usda:171477",
    "milk": "usda:171265",
    "coffee": "usda:171890",
    "bee hoon": "usda:168914",
}


@pytest.fixture(autouse=True)
async def foods(uow: UowFactory) -> None:
    await stocked(uow)


@pytest.mark.parametrize(("name", "food_id"), EVERYDAY.items())
async def test_an_everyday_name_resolves_to_one_food(
    uow: UowFactory, alice: UserId, name: str, food_id: str
) -> None:
    resolved = await food_entry.resolve(uow, alice, [FoodRequest(name, grams=D(100))])
    assert [f.id for f in resolved.foods if f] == [food_id]


async def test_a_dish_that_is_not_a_single_food_asks_for_an_estimate_not_a_weak_match(
    uow: UowFactory, alice: UserId
) -> None:
    for dish in ("chicken rice", "laksa", "nasi lemak"):
        with pytest.raises(NeedsAnswer, match="no usable estimate"):
            await food_entry.resolve(uow, alice, [FoodRequest(dish, grams=D(100))])
