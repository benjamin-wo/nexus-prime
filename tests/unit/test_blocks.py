"""The block catalogue and layout contract (ADR 0009, plan step 1.1).

``tests/unit/fixtures/blocks_contract.json`` is built from the catalogue here and checked by
``web/src/spaces/types.test.ts`` against the web types, so the two sides cannot drift. After an
intended change, rewrite it with ``UPDATE_BLOCKS_FIXTURE=1 uv run pytest tests/unit/test_blocks.py``
(and update the web types to match).
"""

import json
import os
from dataclasses import asdict
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from nexus.domain.blocks import (
    CATALOGUE,
    MAX_BLOCKS,
    MAX_HEADING,
    TERMINAL,
    Beyond,
    BlockName,
    BlockStatus,
    ItemKind,
    Layout,
    LayoutError,
    Look,
    Reference,
    SpaceItem,
    check_layout,
    contract,
    fallback_chain,
    limit_problem,
    live_blocks,
    needs_reshape,
    parse_layout,
    resolve_block,
    resolve_items,
    validate_layout,
)

FIXTURE = Path(__file__).parent / "fixtures" / "blocks_contract.json"

NAMES = ["race", "trend", "fill", "table", "layers", "flags", "list", "notes"]
# Subjects a description must not be written around: blocks are filed by question.
THEMES = (
    "party", "training", "renovation", "wedding", "birthday", "holiday", "workout",
    "marathon", "running", "gym", "kitchen", "guest", "diet", "budgeting for",
)  # fmt: skip

TIME = SpaceItem("m-time", ItemKind.MEASURE, target=True, timed_distance=True)
COUNT = SpaceItem("m-count", ItemKind.MEASURE, target=True, counts_up=True, units=20)
RESULT = SpaceItem("r-1", ItemKind.RESULT, measure="m-time")
TASK = SpaceItem("t-1", ItemKind.TASK, dated=True)
PERSON = SpaceItem("p-1", ItemKind.PERSON)
COST = SpaceItem("c-1", ItemKind.COST)
NOTE = SpaceItem("n-1", ItemKind.NOTE)
ITEMS = [TIME, COUNT, RESULT, TASK, PERSON, COST, NOTE]


def block(
    name: str,
    items: list[str],
    heading: str = "Heading",
    version: int = 1,
    kinds: list[str] | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {"block": name, "version": version, "items": items, "heading": heading}
    if kinds is not None:
        entry["kinds"] = kinds
    return entry


def problems_of(layout: object, items: list[SpaceItem] = ITEMS) -> list[str]:
    try:
        validate_layout(layout, items)
    except LayoutError as exc:
        return list(exc.problems)
    return []


# --- the catalogue ----------------------------------------------------------------------------


def test_eight_blocks_all_version_one_and_trial() -> None:
    assert [n.value for n in CATALOGUE] == NAMES
    for spec in CATALOGUE.values():
        assert spec.version == 1
        assert spec.status is BlockStatus.TRIAL


def test_entries_are_complete_and_filed_by_question() -> None:
    for name, spec in CATALOGUE.items():
        assert spec.name is name
        assert spec.question.endswith("?"), name
        assert len(spec.description) > 80 and len(spec.when_not_to_use) > 20, name
        assert spec.kinds, name
        text = f"{spec.question} {spec.description} {spec.when_not_to_use}".lower()
        assert not [w for w in THEMES if w in text], (name, [w for w in THEMES if w in text])


def test_layers_is_filed_under_money_not_a_theme() -> None:
    assert CATALOGUE[BlockName.LAYERS].question == "Where is the money going?"


def test_two_looks_by_name_only() -> None:
    assert [look.value for look in Look] == ["track", "party"]


def test_kinds_each_taken_by_a_block_and_list_takes_all() -> None:
    assert set(CATALOGUE[BlockName.LIST].kinds) == set(ItemKind)
    assert {k for s in CATALOGUE.values() for k in s.kinds} == set(ItemKind)


# --- fallbacks --------------------------------------------------------------------------------


@pytest.mark.parametrize("name", list(BlockName))
def test_every_chain_ends_at_list_or_notes_and_its_kinds_fit(name: BlockName) -> None:
    chain = fallback_chain(name)
    assert chain[0] is name
    assert len(set(chain)) == len(chain)
    assert chain[-1] in TERMINAL
    assert CATALOGUE[chain[-1]].fallback is None
    # What the block takes, the end of its chain takes too, so a swap never strands an item.
    assert set(CATALOGUE[name].kinds) <= set(CATALOGUE[chain[-1]].kinds)
    for earlier, later in pairwise(chain):
        assert CATALOGUE[earlier].fallback is later


def test_only_the_terminal_blocks_have_no_fallback() -> None:
    assert {n for n, s in CATALOGUE.items() if s.fallback is None} == TERMINAL


def many(prefix: str, kind: ItemKind, n: int, **facts: Any) -> list[SpaceItem]:
    return [SpaceItem(f"{prefix}{i}", kind, **facts) for i in range(n)]


# For each block: items inside its limits, and items past them (with where the fallback lands).
INSIDE: dict[BlockName, list[SpaceItem]] = {
    BlockName.RACE: [TIME, RESULT],
    BlockName.TREND: [TIME, RESULT],
    BlockName.FILL: [COUNT],
    BlockName.TABLE: many("p", ItemKind.PERSON, 24),
    BlockName.LAYERS: [COST],
    BlockName.FLAGS: many("t", ItemKind.TASK, 12, dated=True),
    BlockName.LIST: ITEMS,
    BlockName.NOTES: [NOTE],
}
PAST: dict[BlockName, tuple[list[SpaceItem], BlockName]] = {
    BlockName.RACE: ([SpaceItem("m", ItemKind.MEASURE, target=True), RESULT], BlockName.TREND),
    # with no measure left there is nothing to plot; no results yet is its own empty state
    BlockName.TREND: ([NOTE], BlockName.LIST),
    BlockName.FILL: ([SpaceItem("m", ItemKind.MEASURE, target=True)], BlockName.LIST),
    BlockName.TABLE: (many("p", ItemKind.PERSON, 25), BlockName.LIST),
    # layers reshapes itself past 10 costs (largest nine and Other) rather than swapping
    BlockName.LAYERS: (many("c", ItemKind.COST, 11), BlockName.LAYERS),
    BlockName.FLAGS: (many("t", ItemKind.TASK, 13, dated=True), BlockName.LIST),
    BlockName.LIST: (many("n", ItemKind.NOTE, 500), BlockName.LIST),
    BlockName.NOTES: (many("n", ItemKind.NOTE, 500), BlockName.NOTES),
}


@pytest.mark.parametrize("name", list(BlockName))
def test_a_block_inside_its_limits_stays(name: BlockName) -> None:
    assert limit_problem(name, INSIDE[name]) is None
    assert resolve_block(name, INSIDE[name]) is name


@pytest.mark.parametrize("name", list(BlockName))
def test_data_past_the_limit_gets_a_fallback_that_ends_at_list_or_notes(name: BlockName) -> None:
    items, landing = PAST[name]
    chosen = resolve_block(name, items)
    assert chosen is landing
    assert chosen in TERMINAL or limit_problem(chosen, items) is None
    if name not in TERMINAL:
        assert limit_problem(name, items) is not None or needs_reshape(name, items)


def test_race_falls_to_trend_even_before_the_first_result() -> None:
    not_timed = SpaceItem("m", ItemKind.MEASURE, target=True)
    assert resolve_block(BlockName.RACE, [not_timed]) is BlockName.TREND
    assert resolve_block(BlockName.TREND, [SpaceItem("m", ItemKind.MEASURE)]) is BlockName.TREND
    # a timed distance with no target is not a race either
    no_target = SpaceItem("m", ItemKind.MEASURE, timed_distance=True)
    assert resolve_block(BlockName.RACE, [no_target, RESULT]) is BlockName.TREND


def test_a_collection_over_nothing_keeps_its_block_for_the_empty_state() -> None:
    for name in (BlockName.TABLE, BlockName.LAYERS, BlockName.FLAGS, BlockName.NOTES):
        assert resolve_block(name, []) is name
    # a measure block always has its measure; without a usable one it falls back
    assert resolve_block(BlockName.RACE, []) is BlockName.LIST


def test_flags_need_a_date() -> None:
    undated = [SpaceItem("t", ItemKind.TASK)]
    assert resolve_block(BlockName.FLAGS, undated) is BlockName.LIST
    assert "date" in (limit_problem(BlockName.FLAGS, undated) or "")


def test_fill_and_layers_reshape_themselves_instead_of_swapping() -> None:
    big = SpaceItem("m", ItemKind.MEASURE, target=True, counts_up=True, units=61)
    assert resolve_block(BlockName.FILL, [big]) is BlockName.FILL
    assert needs_reshape(BlockName.FILL, [big])
    assert not needs_reshape(BlockName.FILL, [COUNT])
    sixty = SpaceItem("m", ItemKind.MEASURE, target=True, counts_up=True, units=60)
    assert not needs_reshape(BlockName.FILL, [sixty])
    eleven = many("c", ItemKind.COST, 11)
    assert resolve_block(BlockName.LAYERS, eleven) is BlockName.LAYERS
    assert needs_reshape(BlockName.LAYERS, eleven)
    assert not needs_reshape(BlockName.LAYERS, many("c", ItemKind.COST, 10))
    assert CATALOGUE[BlockName.TABLE].limits.beyond is Beyond.FALL_BACK


# --- the layout -------------------------------------------------------------------------------


def test_a_valid_layout() -> None:
    layout = {
        "blocks": [
            block("race", ["m-time"], "Race to the target"),
            block("layers", [], "Where the money goes"),
            block("list", ["m-time", "t-1"], "Everything"),
        ]
    }
    parsed = validate_layout(layout, ITEMS)
    assert isinstance(parsed, Layout) and len(parsed.blocks) == 3
    assert validate_layout(parsed, ITEMS) is parsed


def test_one_to_eight_blocks() -> None:
    assert "1 to 8 blocks; this has 0" in " ".join(problems_of({"blocks": []}))
    nine = {"blocks": [block("list", ["t-1"], f"H{i}") for i in range(MAX_BLOCKS + 1)]}
    assert "1 to 8 blocks; this has 9" in " ".join(problems_of(nine))
    # The same data repeated is refused, so eight distinct blocks use distinct items.
    eight = {"blocks": [block("list", [f"x{i}"], f"H{i}") for i in range(MAX_BLOCKS)]}
    many_items = [SpaceItem(f"x{i}", ItemKind.NOTE) for i in range(MAX_BLOCKS)]
    assert problems_of(eight, many_items) == []


def test_unknown_block_and_version_say_what_to_use() -> None:
    [p] = problems_of({"blocks": [block("cake", ["c-1"])]})
    assert "('cake') is not in the catalogue" in p
    assert "race, trend, fill, table, layers, flags, list, notes" in p
    [p] = problems_of({"blocks": [block("layers", ["c-1"], version=2)]})
    assert "no version 2" in p and "version is 1" in p


def test_every_block_declares_how_its_items_are_read() -> None:
    one = {n.value for n, s in CATALOGUE.items() if s.reference is Reference.ONE_MEASURE}
    assert one == {"race", "trend", "fill"}


def test_references_must_be_the_spaces_own_items() -> None:
    [p] = problems_of({"blocks": [block("list", ["someone-elses"])]})
    assert "'someone-elses'" in p and "not one of this space's items" in p
    assert problems_of({"blocks": [block("list", ["n-1"])]}, []) != []
    assert (
        "not one of this space's items"
        in problems_of({"blocks": [block("race", ["m-elsewhere"])]})[0]
    )


def test_a_collection_block_with_no_ids_shows_everything_and_is_valid_over_nothing() -> None:
    for name in ("table", "layers", "flags", "notes", "list"):
        assert problems_of({"blocks": [block(name, [])]}, []) == []
        assert problems_of({"blocks": [block(name, [])]}) == []


def test_a_named_id_must_be_a_kind_the_block_takes() -> None:
    [p] = problems_of({"blocks": [block("table", ["n-1"])]})
    assert "a note item" in p and "table takes: person" in p
    assert "Blocks that take note items: list, notes" in p


def test_a_measure_block_names_exactly_one_measure() -> None:
    for name in ("race", "trend", "fill"):
        [p] = problems_of({"blocks": [block(name, [])]})
        assert "exactly one measure id (this has 0)" in p
        [p] = problems_of({"blocks": [block(name, ["m-time", "m-count"])]})
        assert "exactly one measure id (this has 2)" in p
    # a result is not a measure: it comes along with its measure and is never listed
    [p] = problems_of({"blocks": [block("race", ["r-1"])]})
    assert "needs the id of a measure" in p and "'r-1' is a result item" in p
    assert "never list them" in p
    [p] = problems_of({"blocks": [block("fill", ["p-1"])]})
    assert "a person item" in p


def test_list_kinds_narrow_everything() -> None:
    assert problems_of({"blocks": [block("list", [], kinds=["task", "note"])]}) == []
    [p] = problems_of({"blocks": [block("table", [], kinds=["person"])]})
    assert "only list takes" in p
    [p] = problems_of({"blocks": [block("list", ["t-1"], kinds=["task"])]})
    assert "both items and kinds" in p
    [p] = problems_of({"blocks": [block("list", [], kinds=["task", "task"])]})
    assert "more than once" in p
    [p] = problems_of({"blocks": [block("list", [], kinds=["party"])]})
    assert "'party', which is not an item kind" in p and "measure, result, task" in p


def test_heading_length() -> None:
    ok = {"blocks": [block("list", ["t-1"], "x" * MAX_HEADING)]}
    assert problems_of(ok) == []
    [p] = problems_of({"blocks": [block("list", ["t-1"], "x" * (MAX_HEADING + 1))]})
    assert "Block 1 heading is 41 characters; the most is 40" in p
    assert "heading of 1 to 40" in problems_of({"blocks": [block("list", ["t-1"], "  ")]})[0]


@pytest.mark.parametrize(
    "heading",
    ["<b>Hi</b>", "<script>", "a <i>b", "See https://example.com", "a\nb", "www.example.com"],
)
def test_heading_is_plain_text(heading: str) -> None:
    [p] = problems_of({"blocks": [block("list", ["t-1"], heading)]})
    assert "plain text on one line" in p


@pytest.mark.parametrize("heading", ["Under < 25 minutes", "Over > 10 guests", "5 > 3 & 2 < 4"])
def test_a_bracket_that_is_not_a_tag_is_fine_in_a_heading(heading: str) -> None:
    assert problems_of({"blocks": [block("list", ["t-1"], heading)]}) == []


def test_no_block_repeats_with_the_same_data() -> None:
    twice = {"blocks": [block("list", ["t-1", "n-1"], "A"), block("list", ["n-1", "t-1"], "B")]}
    [p] = problems_of(twice)
    assert "Block 2" in p and "repeats block 1" in p
    # the same block over different data, or different blocks over the same data, are fine
    assert problems_of({"blocks": [block("list", ["t-1"], "A"), block("list", ["n-1"], "B")]}) == []
    assert (
        problems_of({"blocks": [block("flags", ["t-1"], "A"), block("list", ["t-1"], "B")]}) == []
    )


def test_sameness_follows_what_the_blocks_resolve_to() -> None:
    # no ids and every id are the same data
    only_tasks = [TASK]
    [p] = problems_of(
        {"blocks": [block("flags", [], "A"), block("flags", ["t-1"], "B")]}, only_tasks
    )
    assert "repeats block 1" in p
    # list over everything and list narrowed to the only kind there is are the same data too
    [p] = problems_of(
        {"blocks": [block("list", [], "A"), block("list", [], "B", kinds=["task"])]}, only_tasks
    )
    assert "repeats block 1" in p
    # but over more kinds they differ
    both = {"blocks": [block("list", [], "A"), block("list", [], "B", kinds=["task"])]}
    assert problems_of(both) == []
    # over an empty space, two blocks that show nothing repeat only if they would show the same
    assert problems_of({"blocks": [block("table", [], "A"), block("table", [], "B")]}, [])
    empty_kinds = {
        "blocks": [block("list", [], "A", kinds=["task"]), block("list", [], "B", kinds=["note"])]
    }
    assert problems_of(empty_kinds, []) == []
    # a measure block and a collection block are different blocks over the same data: fine
    assert (
        problems_of({"blocks": [block("race", ["m-time"], "A"), block("trend", ["m-time"], "B")]})
        == []
    )
    [p] = problems_of({"blocks": [block("race", ["m-time"], "A"), block("race", ["m-time"], "B")]})
    assert "repeats block 1" in p


def test_an_item_named_twice_in_one_block() -> None:
    [p] = problems_of({"blocks": [block("list", ["t-1", "t-1"])]})
    assert "more than once" in p


def test_unknown_fields_are_refused_with_a_fix() -> None:
    bad = block("list", ["t-1"])
    bad["colour"] = "red"
    [p] = problems_of({"blocks": [bad]})
    assert "unknown field 'colour'" in p and "block, version, items, kinds, heading" in p
    [p] = problems_of({"blocks": [block("list", ["t-1"])], "look": "party"})
    assert "unknown field 'look'" in p and "only: blocks" in p
    with pytest.raises(LayoutError):
        parse_layout({"blocks": [{**block("list", ["t-1"]), "width": 3}]})


def test_missing_and_mistyped_fields() -> None:
    no_heading = {"block": "list", "version": 1, "items": ["t-1"]}
    assert problems_of({"blocks": [no_heading]}) == ["Block 1 is missing 'heading'."]
    assert problems_of("nope") == ['The layout must be an object like {"blocks": [...]}.']
    # items may be left out for a collection: it means every item
    assert problems_of({"blocks": [{"block": "table", "version": 1, "heading": "Guests"}]}) == []
    assert problems_of({"blocks": [block("list", ["t-1"], version=True)]})  # a bool is no version


def test_every_problem_is_reported_at_once() -> None:
    layout = {"blocks": [block("cake", ["c-1"]), block("fill", ["p-1"]), block("list", ["zzz"])]}
    assert len(problems_of(layout)) == 3
    with pytest.raises(LayoutError, match="Fix these and send the whole layout again"):
        validate_layout(layout, ITEMS)


def test_retired_blocks_are_for_saved_layouts_only(monkeypatch: pytest.MonkeyPatch) -> None:
    retired = CATALOGUE[BlockName.NOTES].model_copy(update={"status": BlockStatus.RETIRED})
    monkeypatch.setattr("nexus.domain.blocks.CATALOGUE", {**CATALOGUE, BlockName.NOTES: retired})
    layout = parse_layout({"blocks": [block("notes", [])]})
    assert "retired" in " ".join(check_layout(layout, ITEMS))
    assert check_layout(layout, ITEMS, allow_retired=True) == []


# --- living references ------------------------------------------------------------------------

GUESTS = [SpaceItem(f"p{i}", ItemKind.PERSON) for i in range(3)]


def entry(name: str, items: list[str], kinds: list[str] | None = None) -> Any:
    return parse_layout({"blocks": [block(name, items, kinds=kinds)]}).blocks[0]


def test_an_empty_collection_includes_items_added_later() -> None:
    table = entry("table", [])
    assert [i.id for i in resolve_items(table, GUESTS)] == ["p0", "p1", "p2"]
    assert [i.id for i in resolve_items(table, [*GUESTS, SpaceItem("p9", ItemKind.PERSON)])][
        -1
    ] == "p9"
    assert resolve_items(table, [TASK, COST]) == []  # only its own kinds
    named = entry("table", ["p2", "p0"])
    assert [i.id for i in resolve_items(named, GUESTS)] == ["p2", "p0"]
    assert [i.id for i in resolve_items(entry("list", [], ["task"]), ITEMS)] == ["t-1"]
    assert resolve_items(entry("list", []), ITEMS) == ITEMS


def test_a_measure_block_resolves_to_its_measure_and_its_results() -> None:
    other = SpaceItem("r-other", ItemKind.RESULT, measure="m-count")
    items = [TIME, COUNT, RESULT, other]
    assert [i.id for i in resolve_items(entry("race", ["m-time"]), items)] == ["m-time", "r-1"]
    assert [i.id for i in resolve_items(entry("fill", ["m-count"]), items)] == [
        "m-count",
        "r-other",
    ]
    assert resolve_items(entry("race", ["gone"]), items) == []
    assert resolve_items(entry("race", ["r-1"]), items) == []  # not a measure


def test_saved_layouts_drop_what_was_deleted_and_still_draw() -> None:
    layout = parse_layout(
        {
            "blocks": [
                block("table", ["p0", "p1"], "Named"),
                block("table", ["p9"], "All gone"),
                block("table", [], "Everyone"),
                block("race", ["m-time"], "Race"),
                block("race", ["m-deleted"], "Measure gone"),
                block("list", [], "All", kinds=["task"]),
            ]
        }
    )
    kept = live_blocks(layout, [*GUESTS[:2], TIME, RESULT])
    assert [b.heading for b in kept] == ["Named", "Everyone", "Race", "All"]
    assert kept[0].items == ("p0", "p1")
    shrunk = live_blocks(layout, [GUESTS[1], TIME])
    assert shrunk[0].heading == "Named" and shrunk[0].items == ("p1",)
    # a collection with every named id gone is dropped, never widened to "everyone"
    assert "All gone" not in [b.heading for b in shrunk]
    assert live_blocks(layout, []) != ()  # the unnamed collections still stand
    assert live_blocks(parse_layout({"blocks": [block("race", ["m-time"])]}), []) == ()


# --- the shared fixture -----------------------------------------------------------------------

LAYOUT_CASES: list[dict[str, Any]] = [
    {
        "name": "valid, a measure block and a collection with no ids",
        "layout": {
            "blocks": [
                block("race", ["m-time"], "Race to the target"),
                block("layers", [], "Where the money goes"),
            ]
        },
        "problems": [],
    },
    {
        "name": "valid, every block once",
        "layout": {
            "blocks": [
                block("race", ["m-time"], "A"),
                block("trend", ["m-time"], "B"),
                block("fill", ["m-count"], "C"),
                block("table", [], "D"),
                block("layers", [], "E"),
                block("flags", ["t-1"], "F"),
                block("list", [], "G", kinds=["task", "cost"]),
                block("notes", [], "H"),
            ]
        },
        "problems": [],
    },
    {
        "name": "valid, a heading with a bracket that is not a tag",
        "layout": {"blocks": [block("list", [], "Under < 25 minutes")]},
        "problems": [],
    },
    {
        "name": "unknown block",
        "layout": {"blocks": [block("cake", ["c-1"])]},
        "problems": ["not in the catalogue"],
    },
    {
        "name": "unknown version",
        "layout": {"blocks": [block("race", ["m-time"], version=2)]},
        "problems": ["no version 2"],
    },
    {
        "name": "someone else's item",
        "layout": {"blocks": [block("list", ["not-mine"])]},
        "problems": ["not one of this space's items"],
    },
    {
        "name": "a measure block with no measure",
        "layout": {"blocks": [block("race", [])]},
        "problems": ["exactly one measure id"],
    },
    {
        "name": "a result listed in a measure block",
        "layout": {"blocks": [block("trend", ["m-time", "r-1"])]},
        "problems": ["exactly one measure id", "needs the id of a measure"],
    },
    {
        "name": "heading too long",
        "layout": {"blocks": [block("list", ["t-1"], "x" * 41)]},
        "problems": ["41 characters"],
    },
    {
        "name": "repeated block and data",
        "layout": {"blocks": [block("list", ["t-1"], "A"), block("list", ["t-1"], "B")]},
        "problems": ["repeats block 1"],
    },
    {
        "name": "kinds on a block that is not list",
        "layout": {"blocks": [block("table", [], kinds=["person"])]},
        "problems": ["only list takes"],
    },
    {
        "name": "unknown field",
        "layout": {"blocks": [{**block("list", ["t-1"]), "colour": "red"}]},
        "problems": ["unknown field 'colour'"],
    },
    {"name": "no blocks", "layout": {"blocks": []}, "problems": ["1 to 8 blocks"]},
]


def build_fixture() -> dict[str, Any]:
    cases = [
        {"items": [asdict(i) | {"kind": i.kind.value} for i in ITEMS], **case}
        for case in LAYOUT_CASES
    ]
    return {**contract(), "layout_cases": cases}


def test_fixture_matches_the_catalogue() -> None:
    built = json.dumps(build_fixture(), indent=2, ensure_ascii=False) + "\n"
    if os.environ.get("UPDATE_BLOCKS_FIXTURE"):
        FIXTURE.write_text(built, encoding="utf-8")
    assert FIXTURE.read_text(encoding="utf-8") == built, (
        "blocks_contract.json is out of date; run with UPDATE_BLOCKS_FIXTURE=1 and check "
        "web/src/spaces/types.ts still matches"
    )


@pytest.mark.parametrize("case", LAYOUT_CASES, ids=lambda c: c["name"])
def test_layout_cases(case: dict[str, Any]) -> None:
    found = problems_of(case["layout"])
    assert len(found) == len(case["problems"]), found
    for expected in case["problems"]:
        assert expected in " ".join(found)
