"""The space model (ADR 0009 decision 5, plan step 3.1): item shapes, limits, rules and the
facts handed to the block checks. Every name and figure here is made up."""

from dataclasses import replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest

from nexus.domain.blocks import ItemKind, LayoutError, Look
from nexus.domain.blocks import SpaceItem as BlockItem
from nexus.domain.errors import Conflict, InvalidInput
from nexus.domain.ledger import UserId
from nexus.domain.money import Money
from nexus.domain.spaces import (
    MAX_ACTIVE_SPACES,
    MAX_ITEMS,
    MAX_TITLE,
    CostData,
    Item,
    MeasureData,
    NoteData,
    PersonData,
    ResultData,
    Space,
    SpaceStatus,
    TaskData,
    archive,
    block_items,
    check_can_create,
    edit_item,
    edit_space,
    ids_removed_with,
    item_to_json,
    layout_showing,
    new_item,
    new_space,
    parse_item,
    plain_layout,
    space_currency,
    stated_currency,
    unarchive,
    with_layout,
)

NOW = datetime(2026, 12, 29, 9, 0, tzinfo=UTC)
LATER = datetime(2026, 12, 30, 9, 0, tzinfo=UTC)
USER = UserId(UUID("11111111-1111-1111-1111-111111111111"))


def space(**kw: Any) -> Space:
    return new_space(user_id=USER, title="Spring 10k", look=Look.TRACK, now=NOW, **kw)


def add(sp: Space, items: list[Item], raw: dict[str, Any]) -> list[Item]:
    return [*items, new_item(sp, items, parse_item(raw), NOW)]


def timed(sp: Space, items: list[Item], **kw: Any) -> list[Item]:
    raw = {"kind": "measure", "label": "5 km time", "unit": "distance_time", "distance_m": 5000}
    return add(sp, items, {**raw, **kw})


# --- the space ------------------------------------------------------------------------------


def test_a_new_space_is_active_at_version_one_with_a_plain_layout() -> None:
    sp = space(goal_date=date(2027, 4, 11), budget=Money.of("500", "SGD"))
    assert sp.status is SpaceStatus.ACTIVE
    assert sp.version == 1
    assert sp.archived_at is None
    assert sp.created_at == sp.updated_at == NOW
    assert sp.layout == plain_layout()
    assert sp.budget == Money.of("500", "SGD")
    assert sp.tracks_body is False


@pytest.mark.parametrize("title", ["", "   ", "x" * (MAX_TITLE + 1), "a\u0000b" * 40])
def test_a_title_is_one_to_sixty_characters(title: str) -> None:
    with pytest.raises(InvalidInput):
        space_with(title)


def space_with(title: str) -> Space:
    return new_space(user_id=USER, title=title, look=Look.PARTY, now=NOW)


def test_a_title_is_tidied_and_sixty_is_allowed() -> None:
    assert space_with("  Mia's\n  party  ").title == "Mia's party"
    assert len(space_with("x" * MAX_TITLE).title) == MAX_TITLE


def test_a_budget_must_be_positive() -> None:
    with pytest.raises(InvalidInput):
        space(budget=Money.of("0", "SGD"))
    with pytest.raises(InvalidInput):
        space(budget=Money.of("-5", "SGD"))


def test_the_plain_layout_is_valid_and_has_a_list_and_notes() -> None:
    names = [b.block for b in plain_layout().blocks]
    assert names == ["list", "notes"]
    assert with_layout(space(), plain_layout().model_dump(), [], NOW).version == 2


def test_editing_bumps_the_version_and_time_and_keeps_what_was_not_named() -> None:
    sp = space(goal_date=date(2027, 4, 11))
    edited = edit_space(sp, [], LATER, title="Autumn 10k", look=Look.PARTY)
    assert (edited.title, edited.look) == ("Autumn 10k", Look.PARTY)
    assert edited.goal_date == date(2027, 4, 11)
    assert (edited.version, edited.updated_at) == (2, LATER)
    assert edited.created_at == NOW and edited.id == sp.id and edited.user_id == USER


def test_a_goal_date_and_budget_can_be_cleared() -> None:
    sp = space(goal_date=date(2027, 4, 11), budget=Money.of("500", "SGD"))
    cleared = edit_space(sp, [], LATER, goal_date=None, budget=None)
    assert cleared.goal_date is None and cleared.budget is None


def test_an_edit_that_changes_nothing_keeps_the_version() -> None:
    sp = space()
    assert edit_space(sp, [], LATER, title=sp.title) == sp


def test_a_budget_in_another_currency_than_the_costs_is_refused() -> None:
    sp = space()
    items = add(sp, [], {"kind": "cost", "label": "Venue", "amount": "200", "currency": "SGD"})
    with pytest.raises(InvalidInput, match="SGD"):
        edit_space(sp, items, LATER, budget=Money.of("500", "EUR"))
    assert edit_space(sp, items, LATER, budget=Money.of("500", "SGD")).budget is not None


def test_archiving_and_restoring() -> None:
    sp = space()
    done = archive(sp, LATER)
    assert done.status is SpaceStatus.ARCHIVED
    assert done.archived_at == LATER and done.version == 2
    assert archive(done, LATER + (LATER - NOW)) == done  # already archived: nothing changes
    back = unarchive(done, LATER, active_spaces=3)
    assert back.status is SpaceStatus.ACTIVE and back.archived_at is None and back.version == 3


def test_at_most_twenty_active_spaces() -> None:
    check_can_create(MAX_ACTIVE_SPACES - 1)
    with pytest.raises(Conflict, match="20"):
        check_can_create(MAX_ACTIVE_SPACES)
    with pytest.raises(Conflict):
        unarchive(archive(space(), LATER), LATER, active_spaces=MAX_ACTIVE_SPACES)


def test_nothing_that_users_wrote_shows_in_a_repr() -> None:
    sp = space(tracks_body=True)
    items = add(sp, [], {"kind": "note", "text": "Knee felt tight on the long run secretword"})
    shown = repr(sp) + repr(items[0]) + repr(items[0].data)
    assert "Spring" not in shown
    assert "secretword" not in shown


# --- the item shapes ------------------------------------------------------------------------


def test_each_kind_has_its_own_shape() -> None:
    mid = uuid4()
    cases: list[tuple[dict[str, Any], type[Any]]] = [
        ({"kind": "measure", "label": "Weight", "unit": "number", "unit_label": "kg"}, MeasureData),
        (
            {"kind": "result", "measure_id": str(mid), "value": "72.4", "on": "2026-12-01"},
            ResultData,
        ),
        ({"kind": "task", "title": "Book the venue", "due": "2027-01-05"}, TaskData),
        ({"kind": "person", "name": "Asha", "status": "in"}, PersonData),
        ({"kind": "cost", "label": "Cake", "amount": "45", "currency": "SGD"}, CostData),
        ({"kind": "note", "text": "Gate code is on the fridge"}, NoteData),
    ]
    assert {c[0]["kind"] for c in cases} == {k.value for k in ItemKind}
    for raw, model in cases:
        data = parse_item(raw)
        assert isinstance(data, model)
        assert data.kind == raw["kind"]


@pytest.mark.parametrize(
    "raw",
    [
        {"kind": "task", "title": "x", "colour": "red"},
        {"kind": "person", "name": "Asha", "email": "a@example.com"},
        {"kind": "note", "text": "x", "pinned": True},
        {"kind": "cost", "label": "x", "amount": "1", "currency": "SGD", "paid": True},
        {"kind": "measure", "label": "x", "unit": "count", "adds_up": True, "nope": 1},
        {"kind": "result", "measure_id": str(uuid4()), "value": "1", "on": "2026-12-01", "x": 1},
    ],
)
def test_unknown_fields_are_refused_by_every_kind(raw: dict[str, Any]) -> None:
    with pytest.raises(InvalidInput, match="Extra inputs are not permitted"):
        parse_item(raw)


def test_an_unknown_or_missing_kind_is_refused() -> None:
    for raw in ({"kind": "habit", "title": "x"}, {"title": "x"}):
        with pytest.raises(InvalidInput, match="kind"):
            parse_item(raw)
    with pytest.raises(InvalidInput):
        parse_item("not an object")


def test_the_refusal_never_repeats_what_the_user_wrote() -> None:
    with pytest.raises(InvalidInput) as caught:
        parse_item({"kind": "note", "text": "secretword " * 400})
    assert "secretword" not in str(caught.value)
    with pytest.raises(InvalidInput) as caught:
        parse_item({"kind": "task", "title": "secretword", "due": "secretword"})
    assert "secretword" not in str(caught.value)


def test_a_task_title_is_one_line_up_to_eighty() -> None:
    assert parse_item({"kind": "task", "title": " a \n b "}).model_dump()["title"] == "a b"
    for bad in ("", " ", "x" * 81):
        with pytest.raises(InvalidInput):
            parse_item({"kind": "task", "title": bad})


def test_a_task_is_not_done_until_it_is_ticked() -> None:
    task = parse_item({"kind": "task", "title": "Book"})
    assert isinstance(task, TaskData) and task.done is False and task.due is None


def test_a_person_has_a_status_and_an_optional_note() -> None:
    for status in ("in", "maybe", "out", "waiting"):
        assert parse_item({"kind": "person", "name": "Asha", "status": status})
    with pytest.raises(InvalidInput):
        parse_item({"kind": "person", "name": "Asha", "status": "yes"})
    person = parse_item({"kind": "person", "name": "Asha"})
    assert isinstance(person, PersonData) and person.status == "waiting" and person.note is None


def test_a_note_is_text_up_to_two_thousand_characters_with_line_breaks_kept() -> None:
    note = parse_item({"kind": "note", "text": "one\ntwo"})
    assert isinstance(note, NoteData) and note.text == "one\ntwo"
    with pytest.raises(InvalidInput):
        parse_item({"kind": "note", "text": "x" * 2001})
    with pytest.raises(InvalidInput):
        parse_item({"kind": "note", "text": "  "})


# --- measures -------------------------------------------------------------------------------


def test_a_timed_distance_measure_needs_metres_and_is_lower_is_better() -> None:
    m = parse_item(
        {"kind": "measure", "label": "5 km time", "unit": "distance_time", "distance_m": 5000}
    )
    assert isinstance(m, MeasureData) and m.better == "lower"
    for bad in (
        {"unit": "distance_time"},
        {"unit": "distance_time", "distance_m": 0},
        {"unit": "distance_time", "distance_m": 5000, "better": "higher"},
        {"unit": "distance_time", "distance_m": 5000, "currency": "SGD"},
        {"unit": "distance_time", "distance_m": 5000, "target": "0"},
    ):
        with pytest.raises(InvalidInput):
            parse_item({"kind": "measure", "label": "x", **bad})


def test_a_count_counts_up_to_a_whole_target() -> None:
    m = parse_item(
        {"kind": "measure", "label": "Push-ups", "unit": "count", "adds_up": True, "target": "500"}
    )
    assert isinstance(m, MeasureData) and m.better == "higher" and m.target == Decimal(500)
    for bad in (
        {"target": "12.5"},
        {"target": "0"},
        {"better": "lower"},
        {"distance_m": 5},
        {"unit_label": "kg"},
    ):
        with pytest.raises(InvalidInput):
            parse_item({"kind": "measure", "label": "x", "unit": "count", "adds_up": True, **bad})


def test_a_count_or_amount_must_say_whether_its_results_add_up_and_others_must_not() -> None:
    for unit, extra in (("count", {}), ("amount", {"currency": "SGD"})):
        with pytest.raises(InvalidInput, match="adds_up is required"):
            parse_item({"kind": "measure", "label": "x", "unit": unit, **extra})
        for value in (True, False):
            m = parse_item(
                {"kind": "measure", "label": "x", "unit": unit, "adds_up": value, **extra}
            )
            assert isinstance(m, MeasureData) and m.adds_up is value
        with pytest.raises(InvalidInput):
            parse_item({"kind": "measure", "label": "x", "unit": unit, "adds_up": "yes", **extra})
    others: tuple[tuple[str, dict[str, Any]], ...] = (
        ("distance_time", {"distance_m": 5000}),
        ("number", {}),
    )
    for unit, extra in others:
        with pytest.raises(InvalidInput, match="adds_up does not go"):
            parse_item({"kind": "measure", "label": "x", "unit": unit, "adds_up": True, **extra})
        assert parse_item({"kind": "measure", "label": "x", "unit": unit, **extra})


def test_an_amount_needs_a_currency_and_a_free_number_may_name_a_unit() -> None:
    parse_item(
        {
            "kind": "measure",
            "label": "Saved",
            "unit": "amount",
            "adds_up": True,
            "currency": "SGD",
            "target": "900",
        }
    )
    for bad in ({}, {"currency": "sgd1"}, {"currency": "SGD", "unit_label": "kg"}):
        with pytest.raises(InvalidInput):
            parse_item({"kind": "measure", "label": "x", "unit": "amount", "adds_up": True, **bad})
    weight = parse_item(
        {"kind": "measure", "label": "Weight", "unit": "number", "better": "lower", "target": "70"}
    )
    assert isinstance(weight, MeasureData) and weight.better == "lower"
    with pytest.raises(InvalidInput):
        parse_item({"kind": "measure", "label": "x", "unit": "number", "currency": "SGD"})
    with pytest.raises(InvalidInput):
        parse_item({"kind": "measure", "label": "x", "unit": "number", "unit_label": "k" * 13})


def test_money_and_numbers_are_decimals_never_floats() -> None:
    with pytest.raises(InvalidInput, match="text"):
        parse_item({"kind": "cost", "label": "Cake", "amount": 45.5, "currency": "SGD"})
    with pytest.raises(InvalidInput):
        parse_item({"kind": "measure", "label": "x", "unit": "number", "target": 1.5})
    cost = parse_item({"kind": "cost", "label": "Cake", "amount": 45, "currency": "SGD"})
    assert isinstance(cost, CostData) and cost.amount == Decimal(45)
    with pytest.raises(InvalidInput):
        parse_item({"kind": "cost", "label": "Cake", "amount": "1.00001", "currency": "SGD"})


# --- results --------------------------------------------------------------------------------


def test_a_result_belongs_to_a_measure_in_the_same_space() -> None:
    sp = space()
    items = timed(sp, [])
    mid = items[0].id
    items = add(
        sp, items, {"kind": "result", "measure_id": str(mid), "value": "1510", "on": "2026-12-01"}
    )
    assert items[1].position == 1
    with pytest.raises(InvalidInput, match="measure"):
        add(
            sp,
            items,
            {"kind": "result", "measure_id": str(uuid4()), "value": "1", "on": "2026-12-01"},
        )
    # A result is not a measure.
    with pytest.raises(InvalidInput, match="measure"):
        add(
            sp,
            items,
            {"kind": "result", "measure_id": str(items[1].id), "value": "1", "on": "2026-12-01"},
        )


def test_a_result_value_must_suit_its_measure() -> None:
    sp = space()
    items = timed(sp, [])
    items = add(
        sp, items, {"kind": "measure", "label": "Push-ups", "unit": "count", "adds_up": True}
    )
    mid_time, mid_count = items[0].id, items[1].id

    def result(mid: UUID, value: str) -> list[Item]:
        return add(
            sp,
            items,
            {"kind": "result", "measure_id": str(mid), "value": value, "on": "2026-12-01"},
        )

    assert result(mid_time, "1510.5")  # seconds, tenths allowed
    for bad in ("0", "-3"):
        with pytest.raises(InvalidInput):
            result(mid_time, bad)
    assert result(mid_count, "30")
    for bad in ("30.5", "-1"):
        with pytest.raises(InvalidInput):
            result(mid_count, bad)


def test_deleting_a_measure_deletes_its_results_and_nothing_else() -> None:
    sp = space()
    items = timed(sp, [])
    items = timed(sp, items, label="10 km time", distance_m=10000)
    a, b = items[0].id, items[1].id
    for mid in (a, a, b):
        items = add(
            sp,
            items,
            {"kind": "result", "measure_id": str(mid), "value": "1500", "on": "2026-12-01"},
        )
    items = add(sp, items, {"kind": "note", "text": "hello"})
    gone = ids_removed_with(items, a)
    assert gone == {a, items[2].id, items[3].id}
    assert ids_removed_with(items, items[-1].id) == {items[-1].id}
    assert ids_removed_with(items, uuid4()) == set()


def test_a_measure_with_results_cannot_change_what_it_measures() -> None:
    sp = space()
    items = timed(sp, [])
    items = add(
        sp,
        items,
        {"kind": "result", "measure_id": str(items[0].id), "value": "1500", "on": "2026-12-01"},
    )
    retarget = parse_item(
        {
            "kind": "measure",
            "label": "5 km",
            "unit": "distance_time",
            "distance_m": 5000,
            "target": "1440",
        }
    )
    changed = edit_item(sp, items, items[0].id, retarget, LATER)
    assert changed.data == retarget and changed.updated_at == LATER and changed.position == 0
    other = parse_item({"kind": "measure", "label": "5 km", "unit": "count", "adds_up": True})
    with pytest.raises(InvalidInput, match="results"):
        edit_item(sp, items, items[0].id, other, LATER)
    longer = parse_item(
        {"kind": "measure", "label": "5 km", "unit": "distance_time", "distance_m": 10000}
    )
    with pytest.raises(InvalidInput, match="results"):
        edit_item(sp, items, items[0].id, longer, LATER)


def test_whether_results_add_up_cannot_change_once_results_exist() -> None:
    sp = space()
    count = {"kind": "measure", "label": "Push-ups", "unit": "count"}
    items = add(sp, [], {**count, "adds_up": False})
    flipped = parse_item({**count, "adds_up": True, "target": "30"})
    assert edit_item(sp, items, items[0].id, flipped, LATER)  # fine while it has no results
    items = add(
        sp,
        items,
        {"kind": "result", "measure_id": str(items[0].id), "value": "20", "on": "2026-12-01"},
    )
    with pytest.raises(InvalidInput, match="add up"):
        edit_item(sp, items, items[0].id, flipped, LATER)


def test_a_count_that_stands_alone_becomes_a_plain_number_with_its_results_kept() -> None:
    sp = space()
    count = {"kind": "measure", "label": "Hours slept", "unit": "count", "target": "7"}
    items = add(sp, [], {**count, "adds_up": False})
    mid = str(items[0].id)
    items = add(sp, items, {"kind": "result", "measure_id": mid, "value": "6", "on": "2026-12-01"})
    plain = parse_item(
        {"kind": "measure", "label": "Hours slept", "unit": "number", "unit_label": "hours",
         "better": "higher", "target": "7"}
    )  # fmt: skip
    edited = edit_item(sp, items, items[0].id, plain, LATER)
    assert isinstance(edited.data, MeasureData) and edited.data.target == 7
    items = [edited, items[1]]
    half = {"kind": "result", "measure_id": mid, "value": "5.5", "on": "2026-12-02"}
    assert len(add(sp, items, half)) == 3  # a fraction is fine now, the old result stays
    whole = parse_item({"kind": "measure", "label": "Hours slept", "unit": "number"})
    assert edit_item(sp, items, items[0].id, whole, LATER)  # and a plain number stays one


def test_a_count_that_adds_up_cannot_become_a_plain_number() -> None:
    sp = space()
    items = add(sp, [], {"kind": "measure", "label": "Books", "unit": "count", "adds_up": True})
    mid = str(items[0].id)
    plain = parse_item({"kind": "measure", "label": "Books", "unit": "number"})
    with pytest.raises(InvalidInput, match="add up"):
        edit_item(sp, items, items[0].id, plain, LATER)  # even with no results: the total is lost
    items = add(sp, items, {"kind": "result", "measure_id": mid, "value": "2", "on": "2026-12-01"})
    with pytest.raises(InvalidInput, match="add up"):
        edit_item(sp, items, items[0].id, plain, LATER)


def test_a_plain_number_goes_back_to_a_count_only_if_every_result_is_whole() -> None:
    sp = space()
    items = add(sp, [], {"kind": "measure", "label": "Hours", "unit": "number"})
    mid = str(items[0].id)
    count = parse_item({"kind": "measure", "label": "Hours", "unit": "count", "adds_up": False})
    items = add(sp, items, {"kind": "result", "measure_id": mid, "value": "7", "on": "2026-12-01"})
    assert edit_item(sp, items, items[0].id, count, LATER)  # what Undo of the change does
    items = add(
        sp, items, {"kind": "result", "measure_id": mid, "value": "5.5", "on": "2026-12-02"}
    )
    with pytest.raises(InvalidInput, match="whole"):
        edit_item(sp, items, items[0].id, count, LATER)
    dist = parse_item({"kind": "measure", "label": "Hours", "unit": "distance_time",
                       "distance_m": 5000})  # fmt: skip
    with pytest.raises(InvalidInput, match="results"):
        edit_item(sp, items, items[0].id, dist, LATER)  # no other unit change with results


def test_an_item_keeps_its_kind_when_edited() -> None:
    sp = space()
    items = add(sp, [], {"kind": "task", "title": "Book"})
    ticked = edit_item(
        sp, items, items[0].id, parse_item({"kind": "task", "title": "Book", "done": True}), LATER
    )
    assert isinstance(ticked.data, TaskData) and ticked.data.done
    with pytest.raises(InvalidInput, match="kind"):
        edit_item(sp, items, items[0].id, parse_item({"kind": "note", "text": "x"}), LATER)
    with pytest.raises(InvalidInput):
        edit_item(sp, items, uuid4(), parse_item({"kind": "task", "title": "x"}), LATER)


# --- costs ----------------------------------------------------------------------------------


def test_a_cost_is_planned_or_linked_to_a_transaction_never_both() -> None:
    tx = uuid4()
    parse_item({"kind": "cost", "label": "Venue", "amount": "200", "currency": "SGD"})
    linked = parse_item(
        {"kind": "cost", "label": "Venue", "linked": True, "transaction_id": str(tx)}
    )
    assert isinstance(linked, CostData) and linked.transaction_id == tx and linked.amount is None
    for bad in (
        {"label": "x"},  # neither
        {"label": "x", "amount": "5", "currency": "SGD", "linked": True, "transaction_id": str(tx)},
        {"label": "x", "amount": "5", "currency": "SGD", "transaction_id": str(tx)},
        {"label": "x", "amount": "0", "currency": "SGD"},
        {"label": "x", "amount": "5"},
        {"label": "x", "currency": "SGD", "linked": True, "transaction_id": str(tx)},
    ):
        with pytest.raises(InvalidInput):
            parse_item({"kind": "cost", **bad})


def test_a_new_link_needs_a_transaction_and_a_transaction_links_once_per_space() -> None:
    sp = space()
    tx = uuid4()
    link = {"kind": "cost", "label": "Venue", "linked": True, "transaction_id": str(tx)}
    items = add(sp, [], link)
    with pytest.raises(Conflict, match="already"):
        add(sp, items, {**link, "label": "Venue again"})
    with pytest.raises(InvalidInput, match="transaction"):
        add(sp, [], {"kind": "cost", "label": "Venue", "linked": True})
    # Another space may link the same transaction.
    assert add(space(), [], link)


def test_a_cost_removed_from_the_ledger_is_still_an_item() -> None:
    """Storage sets the link to null when the transaction is deleted for good; the cost stays,
    still marked as linked, so the page can say it was removed."""
    data = parse_item({"kind": "cost", "label": "Venue", "linked": True})
    assert isinstance(data, CostData) and data.linked and data.transaction_id is None


def test_every_cost_is_in_one_currency() -> None:
    sp = space()
    items = add(sp, [], {"kind": "cost", "label": "Cake", "amount": "45", "currency": "SGD"})
    assert space_currency(sp, items) == "SGD"
    with pytest.raises(InvalidInput, match="SGD"):
        add(sp, items, {"kind": "cost", "label": "Hall", "amount": "45", "currency": "EUR"})
    budgeted = space(budget=Money.of("300", "EUR"))
    assert space_currency(budgeted, []) == "EUR"
    with pytest.raises(InvalidInput, match="EUR"):
        add(budgeted, [], {"kind": "cost", "label": "Cake", "amount": "5", "currency": "SGD"})
    assert space_currency(space(), []) is None


# --- limits ---------------------------------------------------------------------------------


def test_at_most_two_hundred_items_in_a_space() -> None:
    sp = space()
    items: list[Item] = []
    for n in range(MAX_ITEMS):
        items = add(sp, items, {"kind": "task", "title": f"Task {n}"})
    assert [i.position for i in items] == list(range(MAX_ITEMS))
    with pytest.raises(Conflict, match="200"):
        add(sp, items, {"kind": "task", "title": "One too many"})


# --- the facts the block checks read ---------------------------------------------------------


def test_items_become_the_facts_the_blocks_check() -> None:
    sp = space()
    items = timed(sp, [], target="1440")
    items = add(
        sp,
        items,
        {"kind": "measure", "label": "Push-ups", "unit": "count", "adds_up": True, "target": "500"},
    )
    items = add(sp, items, {"kind": "measure", "label": "Weight", "unit": "number"})
    items = add(
        sp,
        items,
        {"kind": "result", "measure_id": str(items[0].id), "value": "1500", "on": "2026-12-01"},
    )
    items = add(sp, items, {"kind": "task", "title": "Book", "due": "2027-01-05"})
    items = add(sp, items, {"kind": "task", "title": "Pack"})
    facts = block_items(items)
    assert all(isinstance(f, BlockItem) for f in facts)
    assert [f.id for f in facts] == [str(i.id) for i in items]
    race, push, weight, result, dated, undated = facts
    assert (race.kind, race.target, race.timed_distance, race.counts_up) == (
        ItemKind.MEASURE,
        True,
        True,
        False,
    )
    assert (push.target, push.counts_up, push.units, push.timed_distance) == (
        True,
        True,
        500,
        False,
    )
    assert (weight.target, weight.counts_up, weight.timed_distance) == (False, False, False)
    assert (result.kind, result.measure) == (ItemKind.RESULT, str(items[0].id))
    assert (dated.dated, undated.dated) == (True, False)


# --- layouts ---------------------------------------------------------------------------------


def test_a_layout_is_checked_against_the_space_own_items() -> None:
    sp = space()
    items = timed(sp, [], target="1440")
    mid = str(items[0].id)
    layout = {"blocks": [{"block": "race", "version": 1, "items": [mid], "heading": "Race day"}]}
    edited = with_layout(sp, layout, items, LATER)
    assert edited.version == 2 and edited.updated_at == LATER
    assert edited.layout.blocks[0].items == (mid,)
    other = {"blocks": [{"block": "race", "version": 1, "items": [str(uuid4())], "heading": "x"}]}
    with pytest.raises(LayoutError, match="not one of this space's items"):
        with_layout(sp, other, items, LATER)
    with pytest.raises(LayoutError, match="unknown field"):
        with_layout(sp, {"blocks": [{**layout["blocks"][0], "colour": "red"}]}, items, LATER)


def test_replace_keeps_items_immutable() -> None:
    sp = space()
    items = add(sp, [], {"kind": "task", "title": "Book"})
    with pytest.raises(AttributeError):
        items[0].position = 5  # type: ignore[misc]
    assert replace(items[0], position=5).position == 5


def test_a_figure_is_saved_as_plain_digits() -> None:
    measure = parse_item(
        {"kind": "measure", "label": "Points", "unit": "count", "adds_up": False, "target": "5E+1"}
    )
    assert item_to_json(measure)["target"] == "50"  # never 5E+1


@pytest.mark.parametrize(
    ("unit", "time"), [("seconds", True), ("Sec", True), ("kg", False), (None, False)]
)
def test_a_number_in_seconds_is_a_time(unit: str | None, time: bool) -> None:
    raw = {"kind": "measure", "label": "Plank", "unit": "number", "unit_label": unit}
    measure = parse_item(raw)
    assert isinstance(measure, MeasureData) and measure.is_time is time


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("usd", "USD"),
        ("S$", "SGD"),
        ("us$", "USD"),
        ("€", "EUR"),
        ("£", "GBP"),
        ("$", None),
        (None, None),
    ],
)
def test_a_stated_currency_is_its_code_or_none(text: str | None, code: str | None) -> None:
    assert stated_currency(text) == code


def test_a_sign_that_could_be_two_currencies_is_not_guessed() -> None:
    with pytest.raises(InvalidInput):
        stated_currency("¥")


# --- a block that shows what was just added ---------------------------------------------------


def blocks_of(layout: Any) -> list[tuple[str, str]]:
    return [(b.block, b.heading) for b in layout.blocks]


def test_a_block_that_shows_the_new_item_leaves_the_layout_alone() -> None:
    sp = space()
    items = add(sp, [], {"kind": "person", "name": "Tom"})
    assert layout_showing(sp.layout, items, items[-1]) is sp.layout  # "Everything" lists people


@pytest.mark.parametrize(
    ("raw", "block"),
    [
        ({"kind": "person", "name": "Tom"}, ("table", "People")),
        ({"kind": "cost", "label": "Hall", "amount": "30", "currency": "SGD"}, ("layers", "Costs")),
        ({"kind": "note", "text": "x"}, ("notes", "Notes")),
        ({"kind": "task", "title": "Book"}, ("list", "Tasks")),
        ({"kind": "task", "title": "Book", "due": "2027-01-05"}, ("flags", "Tasks")),
    ],
)
def test_a_new_item_no_block_shows_gets_the_block_for_its_kind(
    raw: dict[str, Any], block: tuple[str, str]
) -> None:
    sp = space()
    items = add(sp, [], {"kind": "task", "title": "Rest", "due": "2027-01-06"})
    flags = {"blocks": [{"block": "flags", "version": 1, "items": [], "heading": "Next"}]}
    sp = with_layout(sp, flags, items, NOW)
    items = add(sp, items, raw)
    grown = layout_showing(sp.layout, items, items[-1])
    if raw["kind"] == "task":  # the flags block already shows every task
        assert grown is sp.layout
        return
    assert grown is not None and blocks_of(grown) == [("flags", "Next"), block]


@pytest.mark.parametrize(
    ("raw", "block"),
    [
        ({"target": "1440"}, "race"),
        ({}, "trend"),
    ],
)
def test_a_new_timed_measure_gets_race_when_it_has_a_target_else_trend(
    raw: dict[str, Any], block: str
) -> None:
    sp = space()
    items = add(sp, [], {"kind": "note", "text": "x"})
    notes = {"blocks": [{"block": "notes", "version": 1, "items": [], "heading": "Notes"}]}
    sp = with_layout(sp, notes, items, NOW)
    items = timed(sp, items, **raw)
    grown = layout_showing(sp.layout, items, items[-1])
    assert grown is not None
    assert [b.block for b in grown.blocks] == ["notes", block]
    assert (
        grown.blocks[-1].items == (str(items[-1].id),) and grown.blocks[-1].heading == "5 km time"
    )


def test_a_new_count_with_a_target_gets_fill() -> None:
    sp = space()
    items = add(sp, [], {"kind": "note", "text": "x"})
    sp = with_layout(
        sp, {"blocks": [{"block": "notes", "version": 1, "heading": "Notes"}]}, items, NOW
    )
    raw = {"kind": "measure", "label": "Books", "unit": "count", "adds_up": True, "target": "24"}
    items = add(sp, items, raw)
    grown = layout_showing(sp.layout, items, items[-1])
    assert grown is not None and grown.blocks[-1].block == "fill"


def test_a_measure_title_that_is_not_plain_text_cannot_be_a_heading() -> None:
    sp = space()
    items = add(sp, [], {"kind": "note", "text": "x"})
    sp = with_layout(
        sp, {"blocks": [{"block": "notes", "version": 1, "heading": "Notes"}]}, items, NOW
    )
    items = timed(sp, items, label="see https://example.com now")
    grown = layout_showing(sp.layout, items, items[-1])
    assert grown is not None and grown.blocks[-1].heading == "Measure"


def test_a_result_is_shown_by_the_block_of_its_measure() -> None:
    sp = space()
    items = timed(sp, [], target="1440")
    items = add(sp, items, {"kind": "note", "text": "x"})
    sp = with_layout(
        sp, {"blocks": [{"block": "notes", "version": 1, "heading": "Notes"}]}, items, NOW
    )
    raw = {"kind": "result", "measure_id": str(items[0].id), "value": "1500", "on": "2026-12-20"}
    items = add(sp, items, raw)
    grown = layout_showing(sp.layout, items, items[-1])
    assert grown is not None and blocks_of(grown) == [("notes", "Notes"), ("race", "5 km time")]


def test_a_full_page_gets_no_block() -> None:
    sp = space()
    items: list[Item] = []
    for n in range(8):
        items = add(sp, items, {"kind": "measure", "label": f"Lap {n}", "unit": "number"})
    blocks = [
        {"block": "trend", "version": 1, "items": [str(m.id)], "heading": f"Lap {n}"}
        for n, m in enumerate(items)
    ]
    sp = with_layout(sp, {"blocks": blocks}, items, NOW)
    items = add(sp, items, {"kind": "person", "name": "Tom"})
    assert layout_showing(sp.layout, items, items[-1]) is None
