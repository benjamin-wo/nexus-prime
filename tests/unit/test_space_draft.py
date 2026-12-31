"""From a composer draft to the domain's space and items, and the one-line summary of a draft."""

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import count
from uuid import UUID, uuid4

import pytest

from nexus.agent.space_composer import DraftItem, Shape, SpaceDraft
from nexus.agent.space_draft import (
    Converted,
    DraftRefused,
    adds_up_of,
    draft_to_space,
    name_contents,
    summarize_draft,
)
from nexus.domain.blocks import ItemKind, Layout, LayoutBlock, Look
from nexus.domain.ledger import UserId
from nexus.domain.money import Money
from nexus.domain.spaces import (
    CostData,
    MeasureData,
    NoteData,
    PersonData,
    PersonStatus,
    ResultData,
    SpaceStatus,
    TaskData,
    UnitKind,
)
from nexus.evals.space_cases import SPACE_CASES, SPACE_KINDS, TODAY, SpaceCase

USER = UserId(uuid4())
NOW = datetime(2026, 9, 28, 4, 0, tzinfo=UTC)
D = Decimal


def item(id_: str, kind: ItemKind, title: str, **rest: object) -> DraftItem:
    return DraftItem(id=id_, kind=kind, title=title, **rest)


def layout(*blocks: tuple[str, tuple[str, ...]]) -> Layout:
    return Layout(
        blocks=tuple(
            LayoutBlock(block=b, version=1, items=ids, heading=b.capitalize()) for b, ids in blocks
        )
    )


def draft(
    items: tuple[DraftItem, ...] = (), *blocks: tuple[str, tuple[str, ...]], **rest: object
) -> SpaceDraft:
    fields: dict[str, object] = {
        "title": "Fitness test", "look": Look.TRACK, "goal_date": None, "budget": None,
        "tracks_body": False,
    }  # fmt: skip
    return SpaceDraft(
        items=items,
        layout=layout(*(blocks or (("list", ()),))),
        **{**fields, **rest},  # type: ignore[arg-type]
    )


def convert(d: SpaceDraft, currency: str = "SGD") -> Converted:
    ids = count(1)
    return draft_to_space(
        d, user_id=USER, currency=currency, today=TODAY, now=NOW,
        new_id=lambda: UUID(int=next(ids)),
    )  # fmt: skip


def data_of(done: Converted, draft_id: str):  # type: ignore[no-untyped-def]
    real = done.ids[draft_id]
    return next(i.data for i in done.items if i.id == real)


# --- one of every kind -------------------------------------------------------------------------

RACE = item("m1", ItemKind.MEASURE, "5k time", shape=Shape.TIME_OVER_DISTANCE,
            distance_km=D(5), target=D(1500))  # fmt: skip


def test_every_kind_converts_with_real_ids_carried_through_the_layout() -> None:
    items = (
        RACE,
        item(
            "r1", ItemKind.RESULT, "Time trial", measure="m1", value=D(1660), on=date(2026, 9, 20)
        ),
        item(
            "m2", ItemKind.MEASURE, "Push-ups", shape=Shape.COUNT_UP, target=D(100), adds_up=False
        ),
        item("m3", ItemKind.MEASURE, "Fund", shape=Shape.AMOUNT, target=D(6000), adds_up=True),
        item("m4", ItemKind.MEASURE, "Weight", shape=Shape.OTHER, unit="kg", target=D("75.5")),
        item("t1", ItemKind.TASK, "Book the venue", due=date(2026, 10, 2), done=True),
        item("p1", ItemKind.PERSON, "Aunt Lin", status="yes"),
        item("c1", ItemKind.COST, "Venue", amount=D(900)),
        item("n1", ItemKind.NOTE, "Bring the folding chairs"),
    )
    d = draft(
        items, ("race", ("m1",)), ("fill", ("m2",)), ("trend", ("m3",)), ("table", ()),
        ("list", ()), goal_date=date(2026, 12, 15), budget=D(2500), tracks_body=True,
        look=Look.PARTY,
    )  # fmt: skip
    done = convert(d)
    space = done.space
    assert (space.title, space.look, space.goal_date, space.tracks_body) == (
        "Fitness test", Look.PARTY, date(2026, 12, 15), True,
    )  # fmt: skip
    assert space.budget == Money.of("2500", "SGD") and space.user_id == USER
    assert space.status is SpaceStatus.ACTIVE and space.version == 1
    assert len(done.items) == 9 and len({i.id for i in done.items}) == 9
    assert set(done.ids) == {i.id for i in items} and all(
        i.space_id == space.id for i in done.items
    )
    assert [b.block for b in space.layout.blocks] == ["race", "fill", "trend", "table", "list"]
    assert space.layout.blocks[0].items == (str(done.ids["m1"]),)
    assert space.layout.blocks[1].items == (str(done.ids["m2"]),)
    race = data_of(done, "m1")
    assert isinstance(race, MeasureData) and race.unit is UnitKind.DISTANCE_TIME
    assert (race.distance_m, race.target) == (5000, D(1500))
    result = data_of(done, "r1")
    assert isinstance(result, ResultData) and result.measure_id == done.ids["m1"]
    assert (result.value, result.on) == (D(1660), date(2026, 9, 20))
    pushups, fund, weight = (data_of(done, k) for k in ("m2", "m3", "m4"))
    assert isinstance(pushups, MeasureData) and pushups.unit is UnitKind.COUNT
    assert pushups.adds_up is False
    assert isinstance(fund, MeasureData) and fund.currency == "SGD" and fund.adds_up is True
    assert isinstance(weight, MeasureData) and weight.unit_label == "kg" and weight.adds_up is None
    task, person, cost, note = (data_of(done, k) for k in ("t1", "p1", "c1", "n1"))
    assert isinstance(task, TaskData) and (task.due, task.done) == (date(2026, 10, 2), True)
    assert isinstance(person, PersonData) and person.name == "Aunt Lin"
    assert person.status is PersonStatus.IN
    assert isinstance(cost, CostData) and (cost.amount, cost.currency) == (D(900), "SGD")
    assert isinstance(note, NoteData) and note.text == "Bring the folding chairs"


@pytest.mark.parametrize(
    ("unit", "label"), [("g", "g"), ("minutes", "minutes"), ("kcal", "kcal"), ("steps", "steps")]
)
def test_an_amount_the_model_gave_a_unit_other_than_money_keeps_that_unit(
    unit: str, label: str
) -> None:
    """ "120g a day" was labelled an amount and came out as "target 120.00 SGD"."""
    measure = item("m1", ItemKind.MEASURE, "Protein", shape=Shape.AMOUNT, unit=unit, target=D(120))
    done = convert(draft((measure,), ("trend", ("m1",))))
    data = data_of(done, "m1")
    assert isinstance(data, MeasureData) and data.unit is UnitKind.NUMBER
    assert (data.unit_label, data.target, data.currency, data.adds_up) == (
        label,
        D(120),
        None,
        None,
    )


@pytest.mark.parametrize("unit", [None, "", "SGD", "dollars", "$", "S$", "EUR"])
def test_an_amount_with_no_unit_or_a_currency_for_one_stays_money(unit: str | None) -> None:
    measure = item("m1", ItemKind.MEASURE, "Fund", shape=Shape.AMOUNT, unit=unit, target=D(500))
    data = data_of(convert(draft((measure,), ("trend", ("m1",)))), "m1")
    assert isinstance(data, MeasureData) and data.unit is UnitKind.AMOUNT
    assert data.currency == ("EUR" if unit == "EUR" else "SGD")
    assert adds_up_of(measure) is False  # an amount that stands alone, as before


def test_an_amount_with_a_stated_currency_stays_money_whatever_its_unit() -> None:
    measure = item(
        "m1", ItemKind.MEASURE, "Spent", shape=Shape.AMOUNT, unit="yen", currency="JPY",
        target=D(9000),
    )  # fmt: skip
    data = data_of(convert(draft((measure,), ("trend", ("m1",)))), "m1")
    assert isinstance(data, MeasureData) and (data.unit, data.currency) == (UnitKind.AMOUNT, "JPY")


def test_the_users_currency_goes_on_the_budget_costs_and_amounts() -> None:
    d = draft((item("c1", ItemKind.COST, "Venue", amount=D(900)),), ("layers", ()), budget=D(2500))
    done = convert(d, " usd ")
    assert done.space.budget == Money.of("2500", "USD")
    assert data_of(done, "c1").currency == "USD"


def test_a_budget_written_in_another_currency_stays_in_it() -> None:
    d = draft(
        (item("c1", ItemKind.COST, "Hotel", amount=D(1800)),),
        ("layers", ()),
        budget=D(5000),
        budget_currency="eur",
    )
    done = convert(d)  # the user's own currency is SGD
    assert done.space.budget == Money.of("5000", "EUR")
    assert data_of(done, "c1").currency == "EUR"  # no other was written: the space's own
    assert "budget EUR 5,000" in summarize_draft(d, today=TODAY, currency="SGD")


def test_a_trip_budgeted_in_yen_is_all_in_yen() -> None:
    items = (
        item("c1", ItemKind.COST, "Hotel", amount=D(180000), currency="JPY"),
        item("m1", ItemKind.MEASURE, "Spent", shape=Shape.AMOUNT, currency="JPY"),
    )
    done = convert(draft(items, ("layers", ()), budget=D(500000), budget_currency="JPY"))
    assert done.space.budget == Money.of("500000", "JPY")
    assert data_of(done, "c1").currency == data_of(done, "m1").currency == "JPY"


def test_costs_alone_in_another_currency_set_the_spaces_currency() -> None:
    items = (
        item("c1", ItemKind.COST, "Hotel", amount=D(300), currency="USD"),
        item("c2", ItemKind.COST, "Taxi", amount=D(40)),
    )
    done = convert(draft(items, ("layers", ())))
    assert [data_of(done, i).currency for i in ("c1", "c2")] == ["USD", "USD"]


def test_a_cost_in_a_different_currency_than_the_budget_is_refused_not_relabelled() -> None:
    items = (item("c1", ItemKind.COST, "Deposit", amount=D(300), currency="USD"),)
    message = refused(draft(items, ("layers", ()), budget=D(2000)))
    assert message.startswith("Item 'c1' (cost) was refused")
    assert "SGD" in message and "USD" in message and "convert" in message
    mixed = (
        item("c1", ItemKind.COST, "Hotel", amount=D(300), currency="USD"),
        item("c2", ItemKind.COST, "Taxi", amount=D(4000), currency="JPY"),
    )
    assert "USD" in refused(draft(mixed, ("layers", ())))


def test_a_bare_dollar_sign_is_the_users_own_currency() -> None:
    items = (item("c1", ItemKind.COST, "Cake", amount=D(45), currency="$"),)
    done = convert(draft(items, ("layers", ()), budget=D(500), budget_currency="$"))
    assert data_of(done, "c1").currency == "SGD" and done.space.budget == Money.of("500", "SGD")
    assert "currency" in refused(draft(items, ("layers", ()), budget=D(5), budget_currency="euros"))


def test_a_stated_result_with_no_date_gets_the_users_today() -> None:
    items = (RACE, item("r1", ItemKind.RESULT, "Run", measure="m1", value=D(923)))
    done = convert(draft(items, ("race", ("m1",))))
    assert data_of(done, "r1").on == TODAY


def test_a_result_listed_before_its_measure_still_converts_and_comes_after_it() -> None:
    items = (item("r1", ItemKind.RESULT, "Run", measure="m1", value=D(923)), RACE)
    done = convert(draft(items, ("race", ("m1",))))
    assert [i.data.kind for i in done.items] == ["measure", "result"]
    assert [i.position for i in done.items] == [0, 1]


def test_a_course_is_in_metres_and_rounded_to_a_whole_one() -> None:
    half = item(
        "m1", ItemKind.MEASURE, "Half", shape=Shape.TIME_OVER_DISTANCE, distance_km=D("21.0975")
    )
    done = convert(draft((half,), ("trend", ("m1",))))
    assert data_of(done, "m1").distance_m == 21098


@pytest.mark.parametrize(
    ("text", "status"),
    [
        ("yes", PersonStatus.IN), ("Confirmed", PersonStatus.IN), ("in", PersonStatus.IN),
        ("no", PersonStatus.OUT), ("declined", PersonStatus.OUT),
        ("maybe", PersonStatus.MAYBE),
        ("invited", PersonStatus.WAITING), (None, PersonStatus.WAITING),
        ("haven't replied", PersonStatus.WAITING), ("  ", PersonStatus.WAITING),
    ],
)  # fmt: skip
def test_a_persons_status_becomes_the_domains(text: str | None, status: PersonStatus) -> None:
    done = convert(draft((item("p1", ItemKind.PERSON, "Mei", status=text),), ("table", ())))
    assert data_of(done, "p1").status is status


# --- adds up -----------------------------------------------------------------------------------


def test_adds_up_is_what_the_draft_says_else_the_usual_reading() -> None:
    def measure(shape: Shape, adds: bool | None) -> DraftItem:
        return item("m1", ItemKind.MEASURE, "Thing", shape=shape, adds_up=adds)

    assert adds_up_of(measure(Shape.COUNT_UP, None)) is True  # a count adds up
    assert adds_up_of(measure(Shape.AMOUNT, None)) is False  # a balance stands alone
    assert adds_up_of(measure(Shape.COUNT_UP, False)) is False
    assert adds_up_of(measure(Shape.AMOUNT, True)) is True
    assert adds_up_of(measure(Shape.OTHER, True)) is None  # no such thing for a free number
    assert adds_up_of(measure(Shape.TIME_OVER_DISTANCE, True)) is None
    assert adds_up_of(item("t1", ItemKind.TASK, "x")) is None


def test_an_unsaid_adds_up_still_converts_for_counts_and_amounts() -> None:
    items = (
        item("m1", ItemKind.MEASURE, "Books", shape=Shape.COUNT_UP, target=D(24)),
        item("m2", ItemKind.MEASURE, "Jar", shape=Shape.AMOUNT),
    )
    done = convert(draft(items, ("fill", ("m1",)), ("trend", ("m2",))))
    assert (data_of(done, "m1").adds_up, data_of(done, "m2").adds_up) == (True, False)


def test_a_stray_adds_up_on_a_time_or_a_free_number_is_left_off() -> None:
    items = (
        item(
            "m1",
            ItemKind.MEASURE,
            "Run",
            shape=Shape.TIME_OVER_DISTANCE,
            distance_km=D(5),
            adds_up=True,
        ),
        item("m2", ItemKind.MEASURE, "Weight", shape=Shape.OTHER, adds_up=False),
    )
    done = convert(draft(items, ("trend", ("m1",)), ("trend", ("m2",))))
    assert {data_of(done, k).adds_up for k in ("m1", "m2")} == {None}


# --- what the domain refuses -------------------------------------------------------------------


def refused(d: SpaceDraft, **kw: str) -> str:
    with pytest.raises(DraftRefused) as info:
        convert(d, **kw)
    return str(info.value)


def test_a_name_too_long_for_the_domain_is_refused_naming_the_item_not_the_words() -> None:
    long = "SECRETNAME " * 8
    message = refused(draft((item("p1", ItemKind.PERSON, long),), ("table", ())))
    assert "Item 'p1' (person) was refused" in message and "name" in message
    assert "SECRETNAME" not in message


def _m(shape: Shape, **rest: object) -> DraftItem:
    return item("m1", ItemKind.MEASURE, "Thing", shape=shape, **rest)


TIMED = Shape.TIME_OVER_DISTANCE
REFUSED_ITEMS = [
    (_m(Shape.COUNT_UP, target=D("2.5")), "whole number"),
    (_m(TIMED, target=D(900)), "distance"),
    (_m(TIMED, distance_km=D(5), target=D(400000)), "seconds"),
    (_m(TIMED, distance_km=D(2000)), "metres"),
    (item("c1", ItemKind.COST, "Venue"), "amount"),
    (item("c1", ItemKind.COST, "Venue", amount=D(0)), "amount"),
    (item("r1", ItemKind.RESULT, "x", measure="zz", value=D(1)), "measure"),
    (item("r1", ItemKind.RESULT, "x", measure="m0"), "value"),
]


@pytest.mark.parametrize(("bad", "mentions"), REFUSED_ITEMS)
def test_what_the_domain_refuses_comes_back_as_one_clear_error(
    bad: DraftItem, mentions: str
) -> None:
    d = draft((item("m0", ItemKind.MEASURE, "Base", shape=Shape.OTHER), bad), ("list", ()))
    message = refused(d)
    assert message.startswith(f"Item '{bad.id}' ({bad.kind}) was refused")
    assert mentions in message


def test_a_count_result_must_be_a_whole_number() -> None:
    items = (
        item("m1", ItemKind.MEASURE, "Books", shape=Shape.COUNT_UP),
        item("r1", ItemKind.RESULT, "x", measure="m1", value=D("2.5")),
    )
    assert "whole number" in refused(draft(items, ("fill", ("m1",))))


def test_the_space_itself_is_checked() -> None:
    assert "currency" in refused(draft(budget=D(100)), currency="dollars")
    assert refused(draft(budget=D(0))).startswith("The space was refused")
    assert refused(draft(title="x" * 80)).startswith("The space was refused")


def test_a_layout_that_does_not_fit_the_items_is_refused_in_the_validators_words() -> None:
    d = draft((item("t1", ItemKind.TASK, "Book"),), ("fill", ("t1",)))
    assert "needs the id of a measure" in refused(d)
    d = draft((), ("race", ("ghost",)))
    assert "'ghost', which is not in the draft" in refused(d)


def test_a_repeated_draft_id_is_refused() -> None:
    twice = (item("n1", ItemKind.NOTE, "a"), item("n1", ItemKind.NOTE, "b"))
    assert "twice" in refused(draft(twice, ("notes", ())))


# --- every case's plausible draft converts -----------------------------------------------------


def plausible(case: SpaceCase) -> SpaceDraft:
    """A draft a good model could give for a case: the expected facts in the items they belong
    to, and the layout its first good block asks for."""
    e = case.expect
    figures = [D(f) for f in e.figures]
    items: list[DraftItem] = []
    first = case.good[0] if case.good else "list"
    block: tuple[str, tuple[str, ...]] = (first, ())
    if first == "race":
        items.append(item("m1", ItemKind.MEASURE, "5k time", shape=Shape.TIME_OVER_DISTANCE,
                          distance_km=D(5), target=(figures or [D(1500)])[0]))  # fmt: skip
        block = ("race", ("m1",))
    elif first in ("trend", "fill"):
        shape = Shape.COUNT_UP if first == "fill" else Shape.OTHER
        adds = e.adds_up if shape is Shape.COUNT_UP else None
        target = figures[0] if figures else None
        if shape is Shape.COUNT_UP and target is not None and target != target.to_integral():
            target = None
        items.append(item("m1", ItemKind.MEASURE, "Progress", shape=shape, target=target,
                          unit="units", adds_up=adds))  # fmt: skip
        block = (first, ("m1",))
    for n, f in enumerate(figures[1:] if items else (), start=1):
        if first == "fill" and f != f.to_integral():
            continue
        items.append(item(f"r{n}", ItemKind.RESULT, "Result", measure="m1", value=f))
    if first == "layers" or (e.budget and not items):
        items += [
            item(f"c{n}", ItemKind.COST, f"Cost {n}", amount=f) for n, f in enumerate(figures)
        ]
    items += [item(f"p{n}", ItemKind.PERSON, name) for n, name in enumerate(e.people)]
    items += [
        item(f"t{n}", ItemKind.TASK, f"Step {n}", due=date.fromisoformat(d))
        for n, d in enumerate(e.dates)
    ]
    if first in ("list", "notes") or not items:
        items.append(item("n1", ItemKind.NOTE, "Something to remember"))
    blocks = [block] if block[0] != "list" else []
    blocks.append(("list", ()))
    return draft(
        tuple(items), *blocks,
        title=case.id.replace("-", " ").capitalize(),
        goal_date=date.fromisoformat(e.goal_date) if e.goal_date else None,
        budget=D(e.budget) if e.budget else None,
        tracks_body=bool(e.tracks_body),
    )  # fmt: skip


@pytest.mark.parametrize(
    "case", [c for c in SPACE_CASES if c.kind in SPACE_KINDS], ids=lambda c: c.id
)
def test_each_eval_cases_plausible_draft_converts(case: SpaceCase) -> None:
    d = plausible(case)
    done = convert(d)
    assert len(done.items) == len(d.items)
    assert len(done.space.layout.blocks) == len(d.layout.blocks)
    assert done.space.goal_date == d.goal_date and done.space.tracks_body == d.tracks_body
    summary = summarize_draft(d, today=TODAY, currency="SGD")
    assert summary.startswith(d.title) and " · shows: " in summary


# --- the summary -------------------------------------------------------------------------------


def test_the_summary_is_one_plain_line_of_what_the_draft_holds() -> None:
    d = draft(
        (RACE, item("m2", ItemKind.MEASURE, "Push-ups", shape=Shape.COUNT_UP)),
        ("race", ("m1",)),
        ("fill", ("m2",)),
        goal_date=date(2026, 1, 28),
    )
    d = SpaceDraft(
        d.title, d.look, date(2027, 1, 28), None, False, d.items,
        Layout(blocks=(
            LayoutBlock(block="race", version=1, items=("m1",), heading="Race to 14:50"),
            LayoutBlock(block="fill", version=1, items=("m2",), heading="Push-ups to go"),
        )),
    )  # fmt: skip
    assert summarize_draft(d, today=TODAY) == (
        "Fitness test · 28 Jan 2027 · tracks 5k time, Push-ups · "
        "shows: Race to 14:50, Push-ups to go"
    )
    this_year = SpaceDraft(d.title, d.look, date(2026, 12, 9), D(2500), False, (), d.layout)
    assert summarize_draft(this_year, today=TODAY, currency="SGD") == (
        "Fitness test · 9 Dec · budget SGD 2,500 · shows: Race to 14:50, Push-ups to go"
    )
    cents = SpaceDraft(d.title, d.look, None, D("1234.5"), False, (), d.layout)
    assert "budget 1,234.50 ·" in summarize_draft(cents, today=TODAY)


def test_the_summary_names_a_few_measures_and_no_figure_that_is_not_in_the_draft() -> None:
    many = tuple(item(f"m{n}", ItemKind.MEASURE, f"Measure {'abcdef'[n]}") for n in range(6))
    d = draft(many, ("list", ()))
    text = summarize_draft(d, today=TODAY)
    assert "tracks Measure a, Measure b, Measure c, Measure d and more" in text
    assert not re.search(r"\d", text)  # no count, no total, no target worked out
    # A figure in a summary comes from the title, a heading, the date or the budget, nowhere else.
    for case in SPACE_CASES:
        if case.kind not in SPACE_KINDS:
            continue
        plain = plausible(case)
        line = summarize_draft(plain, today=TODAY, currency="SGD")
        allowed = {*re.findall(r"\d+", plain.title)}
        allowed |= {n for i in plain.items for n in re.findall(r"\d+", i.title)}
        allowed |= (
            {str(plain.goal_date.day), str(plain.goal_date.year)} if plain.goal_date else set()
        )
        if plain.budget is not None:
            allowed |= {*re.findall(r"\d+", f"{plain.budget:,.2f}")}
        assert set(re.findall(r"\d+", line)) <= allowed, (case.id, line)


def test_the_preview_counts_each_kind_and_says_what_was_left_out() -> None:
    people = tuple(item(f"p{n}", ItemKind.PERSON, f"Guest {'abcdefghij'[n]}") for n in range(10))
    d = draft(people, ("table", ()))
    assert name_contents(d).startswith("People (10): Guest a, Guest b")
    assert name_contents(d).endswith("Guest h and 2 more")
    few = [(ItemKind.PERSON, "Zed"), (ItemKind.TASK, "Book a band")]
    assert name_contents(d, few).splitlines()[-1] == (
        "Not included (a new space starts with at most 40 items): "
        "people Zed; to do items Book a band"
    )
    many = [(ItemKind.PERSON, f"Guest {n}") for n in range(9)] + [(ItemKind.COST, "Hall")]
    assert name_contents(d, many).splitlines()[-1].endswith(": people (9); costs (1)")
    odd = [(ItemKind.NOTE, "see <b>this</b>"), (ItemKind.NOTE, "https://x.example/a")]
    assert name_contents(d, odd).splitlines()[-1].endswith(": notes (2)")  # unchecked: not shown
