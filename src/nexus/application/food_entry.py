"""Turning what the model said about a meal into items, in code.

The model passes food names, portions and its own estimate of each item (``FoodRequest``);
this works out, for each, where the figures come from and how many grams, and builds the reply
text. The order (``_pick``): the user's own remembered dish of that name (scaled to this meal's
weight, because the portion differs every time they eat it), then the model's estimate when it
is usable (``domain.nutrition.check_ai_estimate``; one outside the bounds is dropped), then a
food-database match that names the food outright, and otherwise a question for the user: a
``NeedsAnswer``, which the agent tool returns as an "Error:" for the model to act on.

Modifiers ("less rice", "extra gravy") scale a component of a composite food by
``domain.nutrition.MODIFIER_SCALES``, but no food in the database has components yet (USDA
foods are single foods), so for now a modifier becomes a note on the item and widens its range
by ``MODIFIER_WIDEN``.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from nexus.application import nutrition as nutrition_cases
from nexus.application import user_foods
from nexus.application.health_consent import may_send_to_ai
from nexus.application.nutrition import DaySummary, ItemInput, build_item
from nexus.application.ports import UnitOfWork
from nexus.domain.errors import InvalidInput, NexusError
from nexus.domain.health_texts import ESTIMATE_DISCLAIMER
from nexus.domain.ledger import UserId
from nexus.domain.nutrition import (
    MAX_GRAMS,
    MODIFIER_WIDEN,
    SOURCE_AI,
    SOURCE_USER,
    Cooking,
    EstimateKind,
    Food,
    FoodItem,
    MealSlot,
    MealTotals,
    Nutrients,
    UserFood,
    check_ai_estimate,
    kcal_range_words,
    meal_totals,
    portion_grams,
    strong_match,
    words,
)

MAX_CANDIDATES = 5  # a food's known portions listed in a question
MAX_NAME = 60
ID_PREFIXES = ("usda:", "sgfoodid:", "custom:")

type UowFactory = Callable[[], UnitOfWork]
AI_OFF = (
    "Error: AI access to health data is off, so I can't read your logs. To turn it on, "
    "open Settings, then Health data, and switch on the one that lets Nexus's AI provider "
    "read your health logs."
)


class NeedsAnswer(NexusError):
    """Something the user has to say before this can be logged. ``kind`` says what is missing
    (``none``: no such food and no usable estimate, ``portion``: how much) so a flow with no
    model in it (the photo flow) can ask the user itself."""

    def __init__(self, message: str, kind: str = "other") -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True, slots=True)
class FoodRequest:
    food: str  # the name the user used: "chicken rice"
    portion: str | None = None  # "1 cup", "1 plate"
    grams: Decimal | None = None  # a weight given, or the model's estimate
    estimated: bool = False  # True when ``grams`` is a guess, not a weighed amount
    cooking: Cooking | None = None
    modifiers: tuple[str, ...] = ()
    # Read from a photo: whatever the amount, it is an estimate (``EstimateKind.ESTIMATED``).
    photo: bool = False
    shown: str | None = None  # what to call it when shown, if not ``food`` (a photo's item name)
    # The model's guess of the item's nutrients, checked: the figures unless the user has their
    # own dish of that name.
    estimate: Nutrients | None = None
    # The weight the model says this item's portion is (what ``estimate`` is for), if it said.
    est_grams: Decimal | None = None


@dataclass(frozen=True, slots=True)
class Resolved:
    inputs: list[ItemInput]
    foods: list[Food | None]  # the food behind each input, same order; None: an AI estimate
    notes: list[str]  # modifiers that only widened a range


def estimate_from(
    kcal: float | Decimal | None,
    protein_g: float | Decimal | None,
    carbs_g: float | Decimal | None,
    fat_g: float | Decimal | None,
) -> Nutrients | None:
    """The model's four figures for an item as checked nutrients; None when one is missing or
    the guess isn't believable (see ``check_ai_estimate``)."""
    if None in (kcal, protein_g, carbs_g, fat_g):
        return None
    try:
        return check_ai_estimate(
            Decimal(str(kcal)), Decimal(str(protein_g)), Decimal(str(carbs_g)), Decimal(str(fat_g))
        )
    except (InvalidInput, ArithmeticError):
        return None


def grams_from(value: float | Decimal | None) -> Decimal | None:
    """The model's weight for a portion as grams; None when missing or not a plausible weight."""
    if value is None:
        return None
    try:
        grams = Decimal(str(value))
    except ArithmeticError:
        return None
    return grams if 0 < grams <= MAX_GRAMS else None


def shown_name(request: FoodRequest) -> str | None:
    """The user's own words for the food, for the confirm card and the day: what they typed or
    the photo's item name; None when all there is is an id (the food's own name is shown)."""
    text = " ".join((request.shown or request.food).split())[:MAX_NAME]
    return None if not text or text.startswith(ID_PREFIXES) else text


async def _pick(uow: UowFactory, user_id: UserId, request: FoodRequest) -> Food | UserFood | None:
    """Where an item's figures come from, in this order: the user's own dish (its name or an
    alias is the food, word for word); the model's usable estimate (None is returned and the
    estimate is used: it answers first, even for a plain food); a database food that names the
    food outright (its name or an everyday name). Otherwise ``NeedsAnswer``."""
    name = request.food.strip()
    if not words(name):
        raise NeedsAnswer("Error: a food needs a name. Ask the user what they ate.")
    if name.startswith(ID_PREFIXES):
        return await nutrition_cases.food(uow(), name)
    dish = await user_foods.find_dish(uow(), user_id, name)
    if dish is not None:
        return dish
    if request.estimate is not None:
        return None
    found = await nutrition_cases.find_foods(uow(), name, limit=MAX_CANDIDATES + 1)
    if found and strong_match(found[0], name):
        return found[0]
    raise NeedsAnswer(
        f"Error: no usable estimate for {name!r}. Call again with est_kcal, est_protein_g, "
        "est_carbs_g, est_fat_g and est_grams for the item as eaten (your rough estimate for a "
        "typical Singapore serving, in line with each other: kcal is about 4 per g of protein "
        "or carbs plus 9 per g of fat). If you can't tell what the food is, ask the user what "
        "it is made of and how much.",
        "none",
    )


def dish_grams(request: FoodRequest, dish: UserFood) -> Decimal:
    """How much of the user's dish this meal is: the weight the user gave, else the model's for
    this meal, else their usual serving. Never a figure kept from the last meal."""
    if request.grams is not None and not request.estimated and not request.photo:
        chosen: Decimal | None = request.grams
    else:
        chosen = request.est_grams or request.grams
    return chosen if chosen is not None and 0 < chosen <= MAX_GRAMS else dish.usual_grams


def _estimate_label(request: FoodRequest) -> tuple[Decimal | None, str]:
    portion_text = (request.portion or "").strip()
    grams = request.grams if request.grams is not None else request.est_grams
    if portion_text:
        return grams, portion_text
    if grams is not None:
        return grams, f"{grams.normalize():f} g"
    return None, "1 serving"


def _grams_and_kind(request: FoodRequest, food: Food) -> tuple[Decimal, str, EstimateKind]:
    portion_text = (request.portion or "").strip()
    if request.photo:
        # The photo's amounts are the model's guess: a known portion's weight is used, but
        # the item still gets the estimated range (plus or minus 30%).
        if request.grams is not None:
            label = portion_text or f"{request.grams.normalize():f} g"
            return request.grams, label, EstimateKind.ESTIMATED
        matched = portion_grams(food, portion_text) if portion_text else None
        if matched is not None:
            return matched[1], portion_text, EstimateKind.ESTIMATED
    if portion_text:
        matched = portion_grams(food, portion_text)
        if matched is not None:
            return matched[1], portion_text, EstimateKind.PORTION
    if request.grams is not None:
        if portion_text:
            return request.grams, portion_text, EstimateKind.ESTIMATED
        kind = EstimateKind.ESTIMATED if request.estimated else EstimateKind.WEIGHED
        return request.grams, f"{request.grams.normalize():f} g", kind
    if request.est_grams is not None:
        return (
            request.est_grams,
            portion_text or f"{request.est_grams.normalize():f} g",
            (EstimateKind.ESTIMATED),
        )
    have = "; ".join(p.label for p in food.portions[:MAX_CANDIDATES])
    options = f" Its known portions: {have}." if have else ""
    what = f"{portion_text!r} is not a portion I know for" if portion_text else "How much of"
    raise NeedsAnswer(
        f"Error: {what} {food.name}.{options} Ask the user how much they had "
        "(a known portion or a weight in grams).",
        "portion",
    )


async def resolve(uow: UowFactory, user_id: UserId, requests: Sequence[FoodRequest]) -> Resolved:
    """Each request to an ``ItemInput`` (``uow`` makes a fresh unit of work per lookup), or
    raise ``NeedsAnswer`` for the first one that needs the user: no usable estimate and no
    outright match, or a matched food without a usable portion."""
    inputs: list[ItemInput] = []
    foods: list[Food | None] = []
    notes: list[str] = []
    for request in requests:
        picked = await _pick(uow, user_id, request)
        mods = [m.strip() for m in request.modifiers if m.strip()]
        widen = MODIFIER_WIDEN if mods else Decimal(0)
        note = ", ".join(mods) or None
        if isinstance(picked, UserFood):
            served = dish_grams(request, picked)
            label = (request.portion or "").strip() or f"{served.normalize():f} g"
            shown = shown_name(request) or picked.name
            if mods:
                notes.append(f"{shown}: {', '.join(mods)}")
            inputs.append(
                ItemInput(
                    None,
                    served,
                    label,
                    EstimateKind.AI_ESTIMATE,
                    None,
                    widen,
                    note,
                    shown,
                    picked.for_grams(served),
                    user=True,
                )
            )
            foods.append(None)
            continue
        food = picked
        grams: Decimal | None = None
        if food is not None:
            try:
                grams, label, kind = _grams_and_kind(request, food)
            except NeedsAnswer:
                if request.estimate is None:
                    raise
                food = None  # a match but no amount: the estimate of the item as eaten
        if food is None:
            grams, label = _estimate_label(request)
            kind = EstimateKind.AI_ESTIMATE
        if mods:
            notes.append(
                f"{food.name if food else shown_name(request) or request.food}: {', '.join(mods)}"
            )
        inputs.append(
            ItemInput(
                food.id if food else None,
                grams or Decimal(1),
                label,
                kind,
                None if food is None else request.cooking,
                widen,
                note,
                shown_name(request),
                request.estimate if food is None else None,
            )
        )
        foods.append(food)
    return Resolved(inputs, foods, notes)


def _line_figures(t: MealTotals) -> str:
    p = t.point
    return (
        f"about {kcal_range_words(t)} · ~{p.protein_g:.0f} g protein · "
        f"{p.carbs_g:.0f} g carbs · {p.fat_g:.0f} g fat"
    )


def _guide(items: Sequence[FoodItem], names: Sequence[str], photo: bool) -> str:
    own = [n for i, n in zip(items, names, strict=True) if i.source_detail == SOURCE_USER]
    parts = [f"Using your numbers for {', '.join(own)}."] if own else []
    if any(i.source_detail == SOURCE_AI for i in items):
        parts.append(ESTIMATE_DISCLAIMER)
    elif not own:
        parts.append("A rough guide from your photo." if photo else "A rough guide.")
    return " ".join(parts)


def logged_text(resolved: Resolved, meal: MealSlot, *, hidden: bool, photo: bool = False) -> str:
    """What was logged, built from the stored figures, for the reply to quote as it is:
    "Logged lunch: chicken rice, about 550-700 kcal · ~30 g protein · 70 g carbs · 20 g fat.
    Estimates by Nexus's AI. They may not be accurate. Tap Edit to adjust." (more than one item:
    a line each and a total). An item from the user's own dish is named ("Using your numbers for
    chicken rice."); a meal of database foods only says "A rough guide." (from a photo: "A rough
    guide from your photo."). With ``hidden`` (numbers-free mode) no number appears."""
    items = [build_item(f, i) for f, i in zip(resolved.foods, resolved.inputs, strict=True)]
    names = [
        (i.name or (f.name if f else "food")).lower()
        for f, i in zip(resolved.foods, resolved.inputs, strict=True)
    ]
    head = f"Logged {meal.value}:"
    if hidden:
        text = f"{head} {', '.join(names)}."
    else:
        guide = _guide(items, names, photo)
        each = [meal_totals([item]) for item in items]
        if len(items) == 1:
            text = f"{head} {names[0]}, {_line_figures(each[0])}. {guide}"
        else:
            lines = [f"- {n}, {_line_figures(t)}" for n, t in zip(names, each, strict=True)]
            text = "\n".join([head, *lines, f"Total: {_line_figures(meal_totals(items))}. {guide}"])
    if resolved.notes:
        text += f" Noted: {'; '.join(resolved.notes)}" + (
            "." if hidden else " (the range is wider for it)."
        )
    return text


def corrected_text(done: user_foods.Corrected, *, hidden: bool) -> str:
    """What a correction did, for the reply to quote as it is."""
    name = (done.item.name or "that").lower()
    if hidden:
        return f"Updated your {name}."
    t = meal_totals([done.item])
    text = f"Updated {name}: {_line_figures(t)}."
    if done.dish is not None:
        text += f" I'll use your numbers for {name} next time, scaled to the portion you have."
    return text


def day_text(summary: DaySummary, names: dict[str, str]) -> str:
    """A day's food log for the model to quote: foods and meal names always, figures unless
    numbers-free mode is on."""
    if not summary.entries:
        return f"{summary.day.isoformat()}: nothing logged."
    lines = [f"{summary.day.isoformat()}:"]
    for entry in summary.entries:
        foods = ", ".join(
            f"{i.name or names.get(i.food_id or '', 'food')} ({i.label})" for i in entry.items
        )
        line = f"- {entry.meal.value}: {foods}"
        if not summary.hidden:
            line += f" [about {kcal_range_words(entry.totals)}]"
        lines.append(line)
    if summary.hidden:
        return "\n".join(lines)
    t = summary.totals
    protein = (
        f"{t.point.protein_g:.0f} g protein (range {t.low.protein_g:.0f}-{t.high.protein_g:.0f})"
    )
    lines.append(
        f"Total: about {kcal_range_words(summary.totals)} (point {t.point.kcal:.0f} kcal), "
        f"{protein}, {t.point.carbs_g:.0f} g carbs, {t.point.fat_g:.0f} g fat"
        + (f", at least {t.point.fibre_g:.0f} g fibre" if t.point.fibre_g is not None else "")
        + "."
    )
    if any(i.source_detail == SOURCE_AI for e in summary.entries for i in e.items):
        lines.append(ESTIMATE_DISCLAIMER)
    r = summary.remaining
    if r is not None:
        lines.append(
            f"Against today's targets: {r.kcal:.0f} kcal and {r.protein_g:.0f} g protein "
            "remaining (a negative number means above the target)."
        )
    return "\n".join(lines)


async def ai_may_read(uow: UnitOfWork, user_id: UserId) -> bool:
    """Whether past meals may go into a tool result the model reads (``may_send_to_ai``)."""
    return await may_send_to_ai(uow, user_id)
