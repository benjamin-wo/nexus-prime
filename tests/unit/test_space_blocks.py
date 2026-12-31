"""What each block is handed (ADR 0009, plan step 3.1): a space and its items turned into finished
figures, the same shapes ``web/src/spaces/types.ts`` declares. The page never works out money,
shares, gaps or day wording, so every one of them is pinned here, including the awkward cases:
empty, one result, ties, over budget, ahead of target, a ledger cost that is gone. Every name
and figure is made up."""

import re
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from nexus.agent.tools.space_text import block_lines
from nexus.domain.blocks import BlockName, Layout, LayoutBlock, Look
from nexus.domain.ledger import UserId
from nexus.domain.money import Money
from nexus.domain.space_blocks import (
    LIST_VISIBLE,
    NOTES_VISIBLE,
    RenderContext,
    day_text,
    format_distance,
    format_seconds,
    goal_text,
    render_block,
    render_space,
    when_text,
)
from nexus.domain.spaces import (
    CostData,
    Item,
    ItemId,
    MeasureData,
    Space,
    edit_space,
    new_item,
    new_space,
    parse_item,
    with_layout,
)

NOW = datetime(2026, 12, 20, 9, 0, tzinfo=UTC)
TODAY = date(2026, 12, 29)
USER = UserId(UUID("11111111-1111-1111-1111-111111111111"))
TYPES_TS = Path(__file__).resolve().parents[2] / "web" / "src" / "spaces" / "types.ts"


def ctx(ledger: Mapping[UUID, Money] | None = None, today: date = TODAY) -> RenderContext:
    return RenderContext(today=today, zone=UTC, home_currency="SGD", ledger=ledger or {})


class Scene:
    """A space and the items added to it, with ids that read in a failure."""

    def __init__(self, **space: Any) -> None:
        self.space: Space = new_space(
            user_id=USER, title="Spring 10k", look=Look.TRACK, now=NOW, **space
        )
        self.items: list[Item] = []

    def add(self, raw: dict[str, Any], *, at: datetime = NOW) -> Item:
        item = new_item(
            self.space,
            self.items,
            parse_item(raw),
            at,
            id=ItemId(UUID(int=len(self.items) + 1)),
        )
        self.items.append(item)
        return item

    def stored(self, raw: dict[str, Any]) -> Item:
        """An item as the database can hand it back but ``new_item`` would refuse: a linked cost
        whose transaction was deleted for good, so its link was cleared."""
        item = Item(
            ItemId(UUID(int=len(self.items) + 1)),
            self.space.id,
            len(self.items),
            parse_item(raw),
            NOW,
            NOW,
        )
        self.items.append(item)
        return item

    def measure(self, **kw: Any) -> Item:
        raw = {"kind": "measure", "label": "5 km time", "unit": "distance_time", "distance_m": 5000}
        return self.add({**raw, **kw})

    def result(self, measure: Item, value: str, on: str) -> Item:
        return self.add({"kind": "result", "measure_id": str(measure.id), "value": value, "on": on})

    def render(
        self,
        block: str,
        *items: Item,
        heading: str = "Heading",
        c: RenderContext | None = None,
        **extra: Any,
    ) -> dict[str, Any]:
        entry = LayoutBlock(
            block=block, version=1, items=tuple(str(i.id) for i in items), heading=heading, **extra
        )
        return dict(render_block(entry, self.space, self.items, c or ctx()))

    def data(self, block: str, *items: Item, c: RenderContext | None = None) -> dict[str, Any]:
        out = self.render(block, *items, c=c)
        assert out["block"] == block, out["block"]
        data: dict[str, Any] = out["data"]
        return data


def fig(text: str, value: float) -> dict[str, Any]:
    return {"text": text, "value": value}


# --- wording and formatting -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        ("0", "0:00"),
        ("45", "0:45"),
        ("60", "1:00"),
        ("1510", "25:10"),
        ("3599", "59:59"),
        ("3600", "1:00:00"),
        ("5025", "1:23:45"),
        ("11.2", "0:11.2"),
        ("1510.50", "25:10.5"),
        ("59.99", "0:59.99"),
    ],
)
def test_seconds_read_as_a_clock(seconds: str, text: str) -> None:
    assert format_seconds(Decimal(seconds)) == text


@pytest.mark.parametrize(
    ("metres", "text"),
    [
        (100, "100 m"),
        (800, "800 m"),
        (1000, "1 km"),
        (5000, "5 km"),
        (10500, "10.5 km"),
        (21097, "21.097 km"),
        (42195, "42.195 km"),
    ],
)
def test_a_course_reads_in_metres_or_kilometres(metres: int, text: str) -> None:
    assert format_distance(metres) == text


def test_days_read_from_the_users_own_today() -> None:
    assert day_text(date(2026, 11, 1), TODAY) == "Sun 1 Nov"
    assert day_text(date(2027, 1, 5), TODAY) == "Tue 5 Jan 2027"  # another year says so
    assert day_text(date(2025, 12, 31), TODAY) == "Wed 31 Dec 2025"
    for offset, text in [
        (0, "Today"),
        (1, "Tomorrow"),
        (-1, "Yesterday"),
        (2, "in 2 days"),
        (-2, "2 days ago"),
        (13, "in 13 days"),
        (-30, "30 days ago"),
        (100, "in 100 days"),
    ]:
        assert when_text(TODAY + timedelta(days=offset), TODAY) == text


def test_the_goal_date_reads_the_same_way() -> None:
    sp = Scene(goal_date=date(2027, 1, 5)).space
    assert goal_text(sp, TODAY) == "in 7 days"
    assert goal_text(sp, date(2027, 1, 5)) == "Today"
    assert goal_text(sp, date(2027, 1, 6)) == "Yesterday"
    assert goal_text(Scene().space, TODAY) is None


# --- race -------------------------------------------------------------------------------------


def race_scene() -> tuple[Scene, Item]:
    s = Scene()
    m = s.measure(target="1440")
    s.result(m, "1620", "2026-11-01")
    s.result(m, "1530", "2026-12-01")
    s.result(m, "1510", "2026-12-15")
    return s, m


def test_race_puts_the_best_result_on_the_course_and_says_the_gap() -> None:
    s, m = race_scene()
    assert s.data("race", m) == {
        "itemId": str(m.id),
        "measure": "5 km time",
        "distance": "5 km",
        "distanceMetres": 5000,
        "target": fig("24:00", 1440.0),
        "start": fig("27:00", 1620.0),
        "best": fig("25:10", 1510.0),
        "gap": "1:10 to go",
        "gapMetres": 231.8,  # 5000 * (1 - 1440 / 1510)
        "gapDistance": "232 m",
        "ahead": None,
        "progress": pytest.approx(110 / 180, abs=1e-4),
        "marks": [
            {
                "itemId": str(UUID(int=2)),
                "label": "Sun 1 Nov",
                "time": fig("27:00", 1620.0),
                "at": 0.0,
            },
            {
                "itemId": str(UUID(int=3)),
                "label": "Tue 1 Dec",
                "time": fig("25:30", 1530.0),
                "at": pytest.approx(90 / 180, abs=1e-4),
            },
            {
                "itemId": str(UUID(int=4)),
                "label": "Tue 15 Dec",
                "time": fig("25:10", 1510.0),
                "at": pytest.approx(110 / 180, abs=1e-4),
            },
        ],
    }


def test_race_with_no_result_yet_has_a_finish_line_and_no_marker() -> None:
    s = Scene()
    m = s.measure(target="1440")
    data = s.data("race", m)
    assert (data["start"], data["best"], data["gap"], data["progress"], data["marks"]) == (
        None,
        None,
        None,
        0.0,
        [],
    )
    assert (data["gapMetres"], data["gapDistance"], data["ahead"]) == (None, None, None)
    assert data["target"] == fig("24:00", 1440.0)


def test_race_with_one_result_starts_and_stands_at_the_same_place() -> None:
    s = Scene()
    m = s.measure(target="1440")
    s.result(m, "1620", "2026-11-01")
    data = s.data("race", m)
    assert data["start"] == data["best"] == fig("27:00", 1620.0)
    assert data["gap"] == "3:00 to go" and data["progress"] == 0.0
    assert [mk["at"] for mk in data["marks"]] == [0.0]


def test_race_at_or_ahead_of_the_target_is_finished_with_no_gap() -> None:
    for best in ("1440", "1400"):
        s = Scene()
        m = s.measure(target="1440")
        s.result(m, "1620", "2026-11-01")
        s.result(m, best, "2026-12-01")
        data = s.data("race", m)
        assert data["gap"] is None and data["progress"] == 1.0
        assert data["marks"][-1]["at"] == 1.0
        assert data["best"] == fig(format_seconds(Decimal(best)), float(best))


def test_race_best_is_the_lowest_time_and_ties_do_not_move_it() -> None:
    s = Scene()
    m = s.measure(target="1440")
    s.result(m, "1500", "2026-11-01")
    s.result(m, "1480", "2026-11-08")
    s.result(m, "1480", "2026-11-15")
    s.result(m, "1530", "2026-12-01")  # slower again
    data = s.data("race", m)
    assert data["best"] == fig("24:40", 1480.0)
    assert data["gap"] == "0:40 to go"
    assert data["progress"] == pytest.approx(20 / 60, abs=1e-4)
    assert [mk["at"] for mk in data["marks"]] == [
        0.0,
        pytest.approx(1 / 3, abs=1e-4),
        pytest.approx(1 / 3, abs=1e-4),
        0.0,
    ]


def test_race_marks_run_oldest_first_whatever_order_they_were_added_in() -> None:
    s = Scene()
    m = s.measure(target="1440")
    s.result(m, "1500", "2026-12-01")
    s.result(m, "1620", "2026-11-01")
    data = s.data("race", m)
    assert data["start"] == fig("27:00", 1620.0)  # the first result by date
    assert [mk["label"] for mk in data["marks"]] == ["Sun 1 Nov", "Tue 1 Dec"]


def test_race_where_the_first_result_already_met_the_target() -> None:
    s = Scene()
    m = s.measure(target="1440")
    s.result(m, "1400", "2026-11-01")
    s.result(m, "1450", "2026-12-01")  # slower later, still behind the line
    data = s.data("race", m)
    assert data["best"] == fig("23:20", 1400.0) and data["gap"] is None and data["progress"] == 1.0
    assert [mk["at"] for mk in data["marks"]] == [1.0, 0.0]


def test_race_counts_only_its_own_measures_results() -> None:
    s = Scene()
    five = s.measure(target="1440")
    ten = s.measure(label="10 km time", distance_m=10000, target="3000")
    s.result(five, "1500", "2026-12-01")
    s.result(ten, "3100", "2026-12-02")
    assert [mk["time"]["text"] for mk in s.data("race", five)["marks"]] == ["25:00"]
    assert s.data("race", ten)["distance"] == "10 km"


def test_race_fractions_of_a_second_are_kept() -> None:
    s = Scene()
    m = s.measure(label="100 m", distance_m=100, target="11.5")
    s.result(m, "12.25", "2026-12-01")
    data = s.data("race", m)
    assert data["target"] == fig("0:11.5", 11.5)
    assert data["gap"] == "0:00.75 to go"


def test_race_says_how_many_metres_short_of_the_line_and_how_far_ahead() -> None:
    def race(target: str, best: str, distance: int = 5000) -> dict[str, Any]:
        s = Scene()
        m = s.measure(target=target, distance_m=distance)
        s.result(m, best, "2026-12-01")
        return s.data("race", m)

    behind = race("1440", "1510")
    assert (behind["gapMetres"], behind["gapDistance"], behind["ahead"]) == (231.8, "232 m", None)
    ahead = race("1440", "1400")
    assert (ahead["gapMetres"], ahead["gapDistance"], ahead["ahead"]) == (
        -142.9, "143 m", "0:40 ahead",
    )  # fmt: skip
    assert ahead["gap"] is None
    level = race("1440", "1440")
    assert (level["gapMetres"], level["gapDistance"], level["ahead"]) == (0.0, "0 m", None)
    far = race("10800", "12000", 42195)  # a 3:00:00 marathon, run in 3:20:00
    assert (far["gapMetres"], far["gapDistance"]) == (4219.5, "4.2 km")
    assert race("10800", "21600", 42195)["gapDistance"] == "21.1 km"
    assert race("11.5", "12.25", 100)["gapDistance"] == "6.1 m"
    assert race("1000", "1000.5", 5000)["gapDistance"] == "2.5 m"
    assert race("1000", "10000", 10000)["gapMetres"] == 9000.0  # a tenth of the pace


def test_race_uses_the_best_result_for_the_gap_not_the_latest() -> None:
    s = Scene()
    m = s.measure(target="1440")
    s.result(m, "1400", "2026-11-01")
    s.result(m, "1500", "2026-12-01")
    data = s.data("race", m)
    assert data["ahead"] == "0:40 ahead" and data["gapMetres"] == -142.9


# --- falling back -----------------------------------------------------------------------------


def test_a_race_without_a_target_is_drawn_as_a_trend() -> None:
    s = Scene()
    m = s.measure()
    s.result(m, "1500", "2026-12-01")
    out = s.render("race", m)
    assert (out["block"], out["fellBackFrom"], out["version"]) == ("trend", "race", 1)
    assert out["heading"] == "Heading"
    assert out["itemIds"] == [str(m.id), str(UUID(int=2))]


def test_a_race_with_nothing_recorded_and_no_target_is_an_empty_trend() -> None:
    s = Scene()
    m = s.measure()
    out = s.render("race", m)
    assert (out["block"], out["fellBackFrom"]) == ("trend", "race")
    assert out["data"]["points"] == [] and out["data"]["target"] is None


def test_a_block_that_was_asked_for_has_no_fell_back_from() -> None:
    s, m = race_scene()
    assert s.render("race", m)["fellBackFrom"] is None


def test_more_people_than_a_table_takes_fall_back_to_a_list_of_the_same_people() -> None:
    s = Scene()
    for n in range(25):
        s.add({"kind": "person", "name": f"Guest {n}", "status": "in"})
    out = s.render("table")
    assert (out["block"], out["fellBackFrom"]) == ("list", "table")
    assert len(out["data"]["rows"]) == 25


def test_undated_tasks_are_a_list_not_flags() -> None:
    s = Scene()
    s.add({"kind": "task", "title": "Pack"})
    out = s.render("flags")
    assert (out["block"], out["fellBackFrom"]) == ("list", "flags")


# --- trend ------------------------------------------------------------------------------------


def test_trend_for_a_number_says_how_far_it_moved_without_judging() -> None:
    s = Scene()
    m = s.add(
        {
            "kind": "measure",
            "label": "Weight",
            "unit": "number",
            "unit_label": "kg",
            "better": "lower",
            "target": "70",
        }
    )
    s.result(m, "74.8", "2026-11-01")
    s.result(m, "73.1", "2026-12-01")
    s.result(m, "72.4", "2026-12-15")
    data = s.data("trend", m)
    assert data["itemId"] == str(m.id) and data["lowerIsBetter"] is True
    assert data["measure"] == "Weight" and data["unit"] == "kg"
    assert data["target"] == fig("70 kg", 70.0)
    assert data["direction"] == "down" and data["change"] == "down 2.4 kg"
    assert data["points"][0] == {
        "itemId": str(UUID(int=2)),
        "date": "2026-11-01",
        "dateText": "Sun 1 Nov",
        "value": fig("74.8 kg", 74.8),
    }
    assert [p["value"]["value"] for p in data["points"]] == [74.8, 73.1, 72.4]


def test_trend_with_one_result_has_no_direction_and_no_change() -> None:
    s = Scene()
    m = s.add({"kind": "measure", "label": "Weight", "unit": "number", "target": "70"})
    s.result(m, "72.4", "2026-12-15")
    data = s.data("trend", m)
    assert (data["direction"], data["change"]) == (None, None)
    assert data["target"] == fig("70", 70.0) and len(data["points"]) == 1


def test_trend_without_a_target_has_none() -> None:
    s = Scene()
    m = s.add({"kind": "measure", "label": "Mood", "unit": "number"})
    s.result(m, "3", "2026-12-14")
    s.result(m, "3", "2026-12-15")
    data = s.data("trend", m)
    assert data["target"] is None and data["unit"] == ""
    assert data["lowerIsBetter"] is None  # a free number that did not say which way is better
    assert (data["direction"], data["change"]) == ("flat", "no change")


def test_trend_of_times_money_and_counts() -> None:
    s = Scene()
    t = s.measure(target="1440")
    s.result(t, "1620", "2026-11-01")
    s.result(t, "1510", "2026-12-01")
    data = s.data("trend", t)
    assert data["unit"] == "" and data["change"] == "down 1:50" and data["direction"] == "down"
    assert data["lowerIsBetter"] is True
    assert data["points"][1]["value"] == fig("25:10", 1510.0)

    saved = s.add(
        {"kind": "measure", "label": "Saved", "unit": "amount", "adds_up": False, "currency": "SGD"}
    )
    s.result(saved, "100", "2026-11-01")
    s.result(saved, "350.5", "2026-12-01")
    data = s.data("trend", saved)
    assert data["unit"] == "SGD" and data["direction"] == "up" and data["change"] == "up 250.50 SGD"
    assert data["lowerIsBetter"] is False
    assert data["points"][1]["value"] == fig("350.50 SGD", 350.5)


def test_trend_of_a_count_runs_a_total() -> None:
    s = Scene()
    m = s.add(
        {"kind": "measure", "label": "Push-ups", "unit": "count", "adds_up": True, "target": "500"}
    )
    s.result(m, "30", "2026-12-01")
    s.result(m, "25", "2026-12-02")
    s.result(m, "40", "2026-12-03")
    data = s.data("trend", m)
    assert [p["value"] for p in data["points"]] == [
        fig("30", 30.0),
        fig("55", 55.0),
        fig("95", 95.0),
    ]
    assert data["change"] == "up 65" and data["unit"] == ""


def test_trend_with_no_results_yet_is_still_a_trend_with_an_empty_line() -> None:
    s = Scene()
    m = s.add(
        {"kind": "measure", "label": "Weight", "unit": "number", "unit_label": "kg", "target": "70"}
    )
    out = s.render("trend", m)
    assert (out["block"], out["fellBackFrom"]) == ("trend", None)
    assert out["itemIds"] == [str(m.id)]
    assert out["data"] == {
        "itemId": str(m.id),
        "measure": "Weight",
        "unit": "kg",
        "points": [],
        "target": fig("70 kg", 70.0),
        "direction": None,
        "change": None,
        "lowerIsBetter": None,
        "hidden": False,
        "checkIns": 0,
        "targetSet": True,
    }


def test_a_time_with_no_distance_reads_as_a_clock_everywhere() -> None:
    s = Scene()
    run = s.add({"kind": "measure", "label": "Run", "unit": "number", "unit_label": "seconds"})
    s.result(run, "970", "2026-12-01")
    s.result(run, "920", "2026-12-08")
    data = s.data("trend", run)
    assert [p["value"]["text"] for p in data["points"]] == ["16:10", "15:20"]
    assert (data["unit"], data["change"]) == ("", "down 0:50")


# --- fill -------------------------------------------------------------------------------------


def count_scene(target: str = "30") -> tuple[Scene, Item]:
    s = Scene()
    m = s.add(
        {
            "kind": "measure",
            "label": "Invitations sent",
            "unit": "count",
            "adds_up": True,
            "target": target,
        }
    )
    return s, m


def test_fill_counts_what_is_done_and_what_is_left_as_plain_numbers() -> None:
    s, m = count_scene()
    s.result(m, "10", "2026-12-01")
    s.result(m, "6", "2026-12-02")
    assert s.data("fill", m) == {
        "itemId": str(m.id),
        "measure": "Invitations sent",
        "done": fig("16", 16.0),
        "total": fig("30", 30.0),
        "remaining": fig("14", 14.0),
        "shape": "marks",
        "fraction": pytest.approx(16 / 30, abs=1e-4),
        "addsUp": True,
        "hidden": False,
    }


def test_fill_with_nothing_done_and_when_done_or_past_the_target() -> None:
    s, m = count_scene("20")
    data = s.data("fill", m)
    assert (data["done"], data["remaining"], data["fraction"]) == (
        fig("0", 0.0),
        fig("20", 20.0),
        0.0,
    )
    s.result(m, "20", "2026-12-01")
    data = s.data("fill", m)
    assert (data["remaining"], data["fraction"]) == (fig("0", 0.0), 1.0)
    s.result(m, "5", "2026-12-02")
    data = s.data("fill", m)
    assert data["done"] == fig("25", 25.0)  # not capped: it is what was done
    assert (data["remaining"], data["fraction"]) == (fig("0", 0.0), 1.0)


def test_fill_is_marks_up_to_sixty_and_a_bar_beyond() -> None:
    sixty, measure = count_scene("60")
    assert sixty.data("fill", measure)["shape"] == "marks"
    s, m = count_scene("61")
    out = s.render("fill", m)
    assert (out["block"], out["fellBackFrom"], out["data"]["shape"]) == ("fill", None, "bar")
    assert out["data"]["total"] == fig("61", 61.0)


def test_fill_without_a_target_is_a_list() -> None:
    s = Scene()
    m = s.add({"kind": "measure", "label": "Push-ups", "unit": "count", "adds_up": True})
    assert s.render("fill", m)["block"] == "list"


def test_results_that_stand_alone_are_never_summed() -> None:
    """Someone logs "did 20 push-ups" a few times: that is 20 at best, not 60."""
    s = Scene()
    m = s.add(
        {
            "kind": "measure",
            "label": "Push-ups in one go",
            "unit": "count",
            "adds_up": False,
            "target": "30",
        }
    )
    s.result(m, "20", "2026-12-01")
    s.result(m, "20", "2026-12-02")
    s.result(m, "18", "2026-12-03")
    s.result(m, "20", "2026-12-04")
    fill = s.data("fill", m)
    assert fill["addsUp"] is False
    assert (fill["done"], fill["remaining"]) == (fig("20", 20.0), fig("10", 10.0))
    assert fill["fraction"] == pytest.approx(20 / 30, abs=1e-4)
    trend = s.data("trend", m)
    assert [p["value"] for p in trend["points"]] == [
        fig("20", 20.0), fig("20", 20.0), fig("18", 18.0), fig("20", 20.0),
    ]  # fmt: skip
    assert (trend["direction"], trend["change"]) == ("flat", "no change")


def test_the_best_result_of_a_stand_alone_count_is_the_highest_and_can_pass_the_target() -> None:
    s = Scene()
    m = s.add(
        {"kind": "measure", "label": "Push-ups", "unit": "count", "adds_up": False, "target": "30"}
    )
    assert s.data("fill", m)["done"] == fig("0", 0.0)  # nothing yet
    s.result(m, "12", "2026-12-01")
    s.result(m, "33", "2026-12-02")
    s.result(m, "25", "2026-12-03")
    fill = s.data("fill", m)
    assert (fill["done"], fill["remaining"], fill["fraction"]) == (
        fig("33", 33.0), fig("0", 0.0), 1.0,
    )  # fmt: skip


def test_results_that_add_up_are_summed_and_plotted_as_a_running_total() -> None:
    s = Scene()
    books = s.add(
        {"kind": "measure", "label": "Books read", "unit": "count", "adds_up": True, "target": "12"}
    )
    for day, n in (("2026-11-01", "2"), ("2026-12-01", "1"), ("2026-12-15", "3")):
        s.result(books, n, day)
    assert s.data("fill", books)["done"] == fig("6", 6.0) and s.data("fill", books)["addsUp"]
    assert [p["value"]["value"] for p in s.data("trend", books)["points"]] == [2.0, 3.0, 6.0]

    saved = s.add(
        {
            "kind": "measure",
            "label": "Put aside",
            "unit": "amount",
            "adds_up": True,
            "currency": "SGD",
        }
    )
    s.result(saved, "100", "2026-11-01")
    s.result(saved, "50.5", "2026-12-01")
    trend = s.data("trend", saved)
    assert [p["value"]["text"] for p in trend["points"]] == ["100.00 SGD", "150.50 SGD"]
    assert trend["change"] == "up 50.50 SGD"


def test_an_amount_that_stands_alone_plots_each_result_as_it_is() -> None:
    s = Scene()
    balance = s.add(
        {
            "kind": "measure",
            "label": "Balance",
            "unit": "amount",
            "adds_up": False,
            "currency": "SGD",
        }
    )
    s.result(balance, "900", "2026-11-01")
    s.result(balance, "700", "2026-12-01")
    trend = s.data("trend", balance)
    assert [p["value"]["value"] for p in trend["points"]] == [900.0, 700.0]
    assert (trend["direction"], trend["change"]) == ("down", "down 200.00 SGD")


# --- table ------------------------------------------------------------------------------------


def test_table_lists_people_and_tallies_the_statuses_in_order() -> None:
    s = Scene()
    people = [("Asha", "in"), ("Ben", "out"), ("Chen", "in"), ("Dara", "waiting"), ("Eli", "maybe")]
    for name, status in people:
        s.add({"kind": "person", "name": name, "status": status, "note": f"{name} note"})
    s.add({"kind": "person", "name": "Fay", "status": "in"})
    data = s.data("table")
    assert data["headline"] == fig("3 in", 3.0)
    assert data["tally"] == [
        {"status": "in", "text": "3 in", "count": 3},
        {"status": "maybe", "text": "1 maybe", "count": 1},
        {"status": "waiting", "text": "1 waiting", "count": 1},
        {"status": "out", "text": "1 out", "count": 1},
    ]
    assert data["rows"][0] == {
        "itemId": str(UUID(int=1)),
        "name": "Asha",
        "status": "in",
        "statusText": "In",
        "note": "Asha note",
    }
    assert [r["statusText"] for r in data["rows"]] == [
        "In",
        "Out",
        "In",
        "Waiting",
        "Maybe",
        "In",
    ]
    assert data["rows"][-1]["note"] is None


def test_table_with_nobody_yet_is_empty_and_not_swapped() -> None:
    out = Scene().render("table")
    assert out["block"] == "table" and out["fellBackFrom"] is None
    assert out["data"] == {"rows": [], "tally": [], "headline": fig("Nobody yet", 0.0)}


def test_table_can_name_some_people_and_takes_exactly_24() -> None:
    s = Scene()
    people = [s.add({"kind": "person", "name": f"G{n}", "status": "in"}) for n in range(24)]
    assert s.render("table")["block"] == "table"
    assert [r["name"] for r in s.data("table", people[3], people[1])["rows"]] == ["G3", "G1"]


# --- layers -----------------------------------------------------------------------------------


def unpaid(amount: str, value: float) -> dict[str, Any]:
    """What a layer says about payment when nothing of it was paid: all of it is still to pay."""
    return {
        "paid": fig("0.00 SGD", 0.0),
        "toPay": fig(amount, value),
        "paidShare": 0.0,
        "words": None,
    }


def cost(s: Scene, label: str, amount: str, currency: str = "SGD") -> Item:
    return s.add({"kind": "cost", "label": label, "amount": amount, "currency": currency})


def test_layers_size_costs_by_share_largest_first_against_the_budget() -> None:
    s = Scene(budget=Money.of("1000", "SGD"))
    cost(s, "Food", "300")
    cost(s, "Venue", "600")
    cost(s, "Cake", "100")
    data = s.data("layers")
    assert data["layers"] == [
        {
            "itemIds": [str(UUID(int=2))],
            "label": "Venue",
            "amount": fig("600.00 SGD", 600.0),
            "share": 0.6,
            "spent": False,
            **unpaid("600.00 SGD", 600.0),
        },
        {
            "itemIds": [str(UUID(int=1))],
            "label": "Food",
            "amount": fig("300.00 SGD", 300.0),
            "share": 0.3,
            "spent": False,
            **unpaid("300.00 SGD", 300.0),
        },
        {
            "itemIds": [str(UUID(int=3))],
            "label": "Cake",
            "amount": fig("100.00 SGD", 100.0),
            "share": 0.1,
            "spent": False,
            **unpaid("100.00 SGD", 100.0),
        },
    ]
    assert data["total"] == fig("1,000.00 SGD", 1000.0)
    assert (data["paid"], data["toPay"]) == (fig("0.00 SGD", 0.0), fig("1,000.00 SGD", 1000.0))
    assert data["budget"] == fig("1,000.00 SGD", 1000.0)
    assert data["left"] == fig("0.00 SGD left", 0.0) and data["over"] is False


@pytest.mark.parametrize(
    ("spent", "line"),
    [
        ("250.50", "total 250.50 SGD, budget 1,000.00 SGD, 749.50 SGD left"),
        ("1030", "total 1,030.00 SGD, budget 1,000.00 SGD, 30.00 SGD over"),
    ],
)
def test_prime_is_told_the_budget_line_once(spent: str, line: str) -> None:
    s = Scene(budget=Money.of("1000", "SGD"))
    cost(s, "Venue", spent)
    entry = LayoutBlock(block="layers", version=1, items=(), heading="Costs")
    assert block_lines(render_block(entry, s.space, s.items, ctx()))[-1].strip() == line


def test_layers_under_budget_says_what_is_left() -> None:
    s = Scene(budget=Money.of("1000", "SGD"))
    cost(s, "Venue", "250.50")
    data = s.data("layers")
    assert data["left"] == fig("749.50 SGD left", 749.5) and data["over"] is False
    assert data["layers"][0]["share"] == 1.0


def test_layers_over_budget_says_how_much_over() -> None:
    s = Scene(budget=Money.of("500", "SGD"))
    cost(s, "Venue", "450")
    cost(s, "Cake", "75.25")
    data = s.data("layers")
    assert data["over"] is True
    assert data["left"] == fig("25.25 SGD over", 25.25)
    assert data["total"] == fig("525.25 SGD", 525.25)


def test_layers_without_a_budget_has_no_budget_or_left() -> None:
    s = Scene()
    cost(s, "Venue", "450")
    data = s.data("layers")
    assert (data["budget"], data["left"], data["over"]) == (None, None, False)
    assert data["total"] == fig("450.00 SGD", 450.0)


def test_layers_with_no_costs_is_empty_in_the_budget_or_home_currency() -> None:
    data = Scene().data("layers")
    assert data == {
        "layers": [],
        "total": fig("Nothing yet", 0.0),
        "paid": fig("0.00 SGD", 0.0),
        "toPay": fig("0.00 SGD", 0.0),
        "budget": None,
        "left": None,
        "over": False,
        "unavailable": [],
    }
    s = Scene(budget=Money.of("20000", "JPY"))
    data = s.data("layers")
    assert data["total"] == fig("Nothing yet", 0.0)
    assert data["left"] == fig("20,000 JPY left", 20000.0)


def test_layers_ties_keep_the_order_the_costs_were_added_in() -> None:
    s = Scene()
    for label in ("B", "A", "C"):
        cost(s, label, "10")
    data = s.data("layers")
    assert [layer["label"] for layer in data["layers"]] == ["B", "A", "C"]
    assert [layer["share"] for layer in data["layers"]] == [pytest.approx(1 / 3, abs=1e-4)] * 3


def test_layers_holds_ten_and_groups_the_rest_as_other_past_ten() -> None:
    s = Scene()
    for n in range(10):
        cost(s, f"C{n}", str(100 - n))
    ten = s.data("layers")
    assert len(ten["layers"]) == 10 and "Other" not in [x["label"] for x in ten["layers"]]

    s.add({"kind": "cost", "label": "Tiny", "amount": "1", "currency": "SGD"})
    data = s.data("layers")
    assert len(data["layers"]) == 10
    assert [x["label"] for x in data["layers"][:9]] == [f"C{n}" for n in range(9)]
    other = data["layers"][9]
    assert other["label"] == "Other"
    assert other["itemIds"] == [str(UUID(int=10)), str(UUID(int=11))]  # C9 (91) and Tiny (1)
    assert other["amount"] == fig("92.00 SGD", 92.0)
    assert data["total"] == fig("956.00 SGD", 956.0)  # 100 + 99 + ... + 91 is 955, and 1
    assert sum(x["share"] for x in data["layers"]) == pytest.approx(1.0, abs=1e-3)


def test_layers_marks_linked_costs_as_spent_and_reads_their_amount_from_the_ledger() -> None:
    s = Scene(budget=Money.of("1000", "SGD"))
    tx = UUID(int=900)
    s.add({"kind": "cost", "label": "Deposit", "linked": True, "transaction_id": str(tx)})
    cost(s, "Cake", "100")
    data = s.data("layers", c=ctx({tx: Money.of("400", "SGD")}))
    assert [(x["label"], x["amount"]["text"], x["spent"]) for x in data["layers"]] == [
        ("Deposit", "400.00 SGD", True),
        ("Cake", "100.00 SGD", False),
    ]
    assert data["total"] == fig("500.00 SGD", 500.0)
    # The ledger moves; the page follows. Nothing was copied.
    data = s.data("layers", c=ctx({tx: Money.of("450", "SGD")}))
    assert data["layers"][0]["amount"]["text"] == "450.00 SGD"


def test_a_cost_whose_transaction_is_gone_is_left_out_not_a_failure() -> None:
    s = Scene()
    s.add(
        {"kind": "cost", "label": "Deposit", "linked": True, "transaction_id": str(UUID(int=900))}
    )
    s.stored({"kind": "cost", "label": "Lost", "linked": True})  # link cleared by the database
    cost(s, "Cake", "100")
    data = s.data("layers")  # the ledger has neither
    assert [x["label"] for x in data["layers"]] == ["Cake"]
    assert data["total"] == fig("100.00 SGD", 100.0)
    assert data["unavailable"] == [
        {"itemId": str(UUID(int=1)), "label": "Deposit", "reason": "removed from your ledger"},
        {"itemId": str(UUID(int=2)), "label": "Lost", "reason": "removed from your ledger"},
    ]


def test_a_cost_in_another_currency_than_the_space_is_left_out_of_the_sum() -> None:
    s = Scene(budget=Money.of("1000", "SGD"))
    cost(s, "Cake", "100")
    tx = UUID(int=900)
    s.add({"kind": "cost", "label": "Hall", "linked": True, "transaction_id": str(tx)})
    data = s.data("layers", c=ctx({tx: Money.of("50", "EUR")}))
    assert [x["label"] for x in data["layers"]] == ["Cake"]
    assert data["total"] == fig("100.00 SGD", 100.0)
    assert data["unavailable"] == [
        {"itemId": str(UUID(int=2)), "label": "Hall", "reason": "in EUR, not SGD"}
    ]


def test_layers_with_everything_removed_says_nothing_yet_and_lists_what_was_left_out() -> None:
    s = Scene(budget=Money.of("500", "SGD"))
    s.add(
        {"kind": "cost", "label": "Deposit", "linked": True, "transaction_id": str(UUID(int=900))}
    )
    data = s.data("layers")
    assert data["layers"] == [] and data["total"] == fig("Nothing yet", 0.0)
    assert data["left"] == fig("500.00 SGD left", 500.0)
    assert [u["label"] for u in data["unavailable"]] == ["Deposit"]


def test_layers_over_ten_counts_only_the_costs_it_can_draw() -> None:
    s = Scene()
    for n in range(10):
        cost(s, f"C{n}", "10")
    s.stored({"kind": "cost", "label": "Gone", "linked": True})
    assert len(s.data("layers")["layers"]) == 10
    assert "Other" not in [x["label"] for x in s.data("layers")["layers"]]


def test_other_is_spent_only_when_every_cost_in_it_is() -> None:
    s = Scene()
    ledger: dict[UUID, Money] = {}
    for n in range(10):
        cost(s, f"C{n}", str(1000 - n))
    for n in range(2):
        tx = UUID(int=900 + n)
        ledger[tx] = Money.of("1", "SGD")
        s.add({"kind": "cost", "label": f"L{n}", "linked": True, "transaction_id": str(tx)})
    other = s.data("layers", c=ctx(ledger))["layers"][-1]
    assert other["label"] == "Other" and other["spent"] is False
    s2 = Scene()
    ledger = {}
    for n in range(11):
        tx = UUID(int=900 + n)
        ledger[tx] = Money.of(str(100 - n), "SGD")
        s2.add({"kind": "cost", "label": f"L{n}", "linked": True, "transaction_id": str(tx)})
    assert s2.data("layers", c=ctx(ledger))["layers"][-1]["spent"] is True


# --- flags ------------------------------------------------------------------------------------


def test_flags_place_dated_tasks_on_a_line_with_the_state_and_words_for_each() -> None:
    s = Scene()
    s.add({"kind": "task", "title": "Book venue", "due": "2026-12-25", "done": True})
    s.add({"kind": "task", "title": "Order cake", "due": "2026-12-27"})
    s.add({"kind": "task", "title": "Send invites", "due": "2026-12-29"})
    s.add({"kind": "task", "title": "Buy gifts", "due": "2027-01-04"})
    s.add({"kind": "task", "title": "Undated"})
    data = s.data("flags")
    assert [(f["label"], f["state"], f["whenText"], f["at"]) for f in data["flags"]] == [
        ("Book venue", "done", "4 days ago", 0.0),
        ("Order cake", "overdue", "2 days ago", pytest.approx(2 / 10, abs=1e-4)),
        ("Send invites", "today", "Today", pytest.approx(4 / 10, abs=1e-4)),
        ("Buy gifts", "ahead", "in 6 days", 1.0),
    ]
    assert data["flags"][0]["date"] == "2026-12-25" and data["flags"][0]["dateText"] == "Fri 25 Dec"
    assert data["flags"][3]["dateText"] == "Mon 4 Jan 2027"
    assert data["flags"][0]["itemId"] == str(UUID(int=1))
    assert data["todayAt"] == pytest.approx(0.4, abs=1e-4)


def test_flags_today_off_either_end_is_none() -> None:
    s = Scene()
    s.add({"kind": "task", "title": "A", "due": "2027-01-04"})
    s.add({"kind": "task", "title": "B", "due": "2027-01-10"})
    assert s.data("flags")["todayAt"] is None
    assert s.data("flags", c=ctx(today=date(2027, 1, 20)))["todayAt"] is None
    assert s.data("flags", c=ctx(today=date(2027, 1, 4)))["todayAt"] == 0.0
    assert s.data("flags", c=ctx(today=date(2027, 1, 10)))["todayAt"] == 1.0


def test_flags_that_fall_on_one_day_sit_in_the_middle() -> None:
    s = Scene()
    s.add({"kind": "task", "title": "A", "due": "2026-12-29"})
    s.add({"kind": "task", "title": "B", "due": "2026-12-29"})
    data = s.data("flags")
    assert [f["at"] for f in data["flags"]] == [0.5, 0.5]
    assert data["todayAt"] == 0.5
    assert [f["label"] for f in data["flags"]] == ["A", "B"]  # ties keep their order


def test_a_done_task_is_done_even_when_late_and_a_late_one_is_overdue() -> None:
    s = Scene()
    s.add({"kind": "task", "title": "A", "due": "2026-12-01", "done": True})
    s.add({"kind": "task", "title": "B", "due": "2026-12-01"})
    assert [f["state"] for f in s.data("flags")["flags"]] == ["done", "overdue"]


def test_flags_holds_twelve_dated_tasks_and_a_thirteenth_makes_a_list() -> None:
    s = Scene()
    for n in range(12):
        s.add({"kind": "task", "title": f"T{n}", "due": "2027-01-01"})
    assert s.render("flags")["block"] == "flags"
    s.add({"kind": "task", "title": "T12", "due": "2027-01-02"})
    out = s.render("flags")
    assert (out["block"], out["fellBackFrom"]) == ("list", "flags")


def test_flags_keeps_undated_tasks_in_a_line_of_their_own_in_the_order_added() -> None:
    s = Scene()
    s.add({"kind": "task", "title": "Pack"})
    s.add({"kind": "task", "title": "Book venue", "due": "2027-01-04"})
    s.add({"kind": "task", "title": "Call Ben", "done": True})
    data = s.data("flags")
    assert [f["label"] for f in data["flags"]] == ["Book venue"]
    assert data["undated"] == [
        {"itemId": str(UUID(int=1)), "label": "Pack", "done": False},
        {"itemId": str(UUID(int=3)), "label": "Call Ben", "done": True},
    ]


def test_flags_with_only_undated_tasks_is_still_a_list() -> None:
    s = Scene()
    s.add({"kind": "task", "title": "Pack"})
    assert s.render("flags")["block"] == "list"


def test_flags_with_no_tasks_yet_is_empty() -> None:
    assert Scene().data("flags") == {"flags": [], "todayAt": None, "undated": []}


# --- list and notes ---------------------------------------------------------------------------


def test_list_gives_every_kind_a_row() -> None:
    s = Scene()
    m = s.measure(target="1440")
    s.result(m, "1510", "2026-12-15")
    s.add({"kind": "task", "title": "Book venue", "due": "2027-01-05", "done": True})
    s.add({"kind": "task", "title": "Pack"})
    s.add({"kind": "person", "name": "Asha", "status": "maybe", "note": "plus one"})
    cost(s, "Cake", "45")
    tx = UUID(int=900)
    s.add({"kind": "cost", "label": "Hall", "linked": True, "transaction_id": str(tx)})
    s.stored({"kind": "cost", "label": "Old", "linked": True})
    s.add({"kind": "note", "text": "Gate code on the fridge"})
    data = s.data("list", c=ctx({tx: Money.of("120", "SGD")}))
    assert data["visible"] == LIST_VISIBLE
    rows = {r["title"]: r for r in data["rows"]}
    assert len(data["rows"]) == 9
    assert rows["5 km time"] == {
        "itemId": str(m.id),
        "kind": "measure",
        "title": "5 km time",
        "detail": "5 km, target 24:00",
        "figure": None,
        "done": None,
    }
    assert rows["25:10"] == {
        "itemId": str(UUID(int=2)),
        "kind": "result",
        "title": "25:10",
        "detail": "5 km time, Tue 15 Dec",
        "figure": fig("25:10", 1510.0),
        "done": None,
    }
    assert rows["Book venue"]["detail"] == "Tue 5 Jan 2027" and rows["Book venue"]["done"] is True
    assert rows["Pack"]["detail"] is None and rows["Pack"]["done"] is False
    assert rows["Asha"]["detail"] == "Maybe, plus one" and rows["Asha"]["figure"] is None
    assert rows["Cake"]["detail"] == "Planned" and rows["Cake"]["figure"] == fig("45.00 SGD", 45.0)
    assert rows["Hall"]["detail"] == "Spent" and rows["Hall"]["figure"] == fig("120.00 SGD", 120.0)
    assert rows["Old"]["detail"] == "Removed from your ledger" and rows["Old"]["figure"] is None
    assert rows["Gate code on the fridge"]["kind"] == "note"


def test_a_list_row_for_a_linked_cost_the_ledger_no_longer_has_says_so() -> None:
    s = Scene()
    s.add({"kind": "cost", "label": "Hall", "linked": True, "transaction_id": str(UUID(int=900))})
    row = s.data("list")["rows"][0]
    assert (row["detail"], row["figure"]) == ("Removed from your ledger", None)


def test_list_can_show_some_kinds_or_some_items_and_an_empty_one_is_empty() -> None:
    s = Scene()
    s.add({"kind": "task", "title": "Pack"})
    note = s.add({"kind": "note", "text": "hello"})
    only_tasks = s.render("list", kinds=("task",))["data"]["rows"]
    assert [r["title"] for r in only_tasks] == ["Pack"]
    assert [r["title"] for r in s.data("list", note)["rows"]] == ["hello"]
    assert Scene().data("list") == {"rows": [], "visible": LIST_VISIBLE}


def test_a_long_note_in_a_list_is_cut_to_one_line() -> None:
    s = Scene()
    s.add({"kind": "note", "text": "First line\nsecond line " + "x" * 200})
    title = s.data("list")["rows"][0]["title"]
    assert title == "First line"
    s2 = Scene()
    s2.add({"kind": "note", "text": "y" * 200})
    shown = s2.data("list")["rows"][0]["title"]
    assert len(shown) <= 80 and shown.endswith("…")


def test_notes_run_newest_first_with_the_day_they_were_written() -> None:
    s = Scene()
    s.add({"kind": "note", "text": "first"}, at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC))
    s.add({"kind": "note", "text": "second"}, at=datetime(2026, 12, 29, 9, 0, tzinfo=UTC))
    s.add({"kind": "note", "text": "third"}, at=datetime(2026, 12, 29, 9, 0, tzinfo=UTC))
    data = s.data("notes")
    assert data["visible"] == NOTES_VISIBLE
    assert [n["text"] for n in data["notes"]] == [
        "third",
        "second",
        "first",
    ]  # ties: later added first
    assert data["notes"][0]["dateText"] == "Today"
    assert data["notes"][2]["dateText"] == "Tue 1 Dec"
    assert data["notes"][0]["itemId"] == str(UUID(int=3))


def test_a_note_is_dated_by_the_users_own_day_not_utc() -> None:
    s = Scene()
    s.add({"kind": "note", "text": "late"}, at=datetime(2026, 12, 28, 20, 0, tzinfo=UTC))
    here = RenderContext(
        today=TODAY, zone=timezone(timedelta(hours=8)), home_currency="SGD", ledger={}
    )
    assert s.data("notes", c=here)["notes"][0]["dateText"] == "Today"
    assert s.data("notes")["notes"][0]["dateText"] == "Yesterday"


def test_notes_with_none_is_empty() -> None:
    assert Scene().data("notes") == {"notes": [], "visible": NOTES_VISIBLE}


# --- a whole space ----------------------------------------------------------------------------


def full_scene() -> Scene:
    s = Scene(budget=Money.of("500", "SGD"), goal_date=date(2027, 1, 5))
    m = s.measure(target="1440")
    s.result(m, "1620", "2026-11-01")
    s.result(m, "1510", "2026-12-15")
    c = s.add(
        {"kind": "measure", "label": "Invites", "unit": "count", "adds_up": True, "target": "30"}
    )
    s.result(c, "12", "2026-12-01")
    w = s.add({"kind": "measure", "label": "Weight", "unit": "number", "unit_label": "kg"})
    s.result(w, "74.8", "2026-11-01")
    s.result(w, "72.4", "2026-12-15")
    s.add({"kind": "person", "name": "Asha", "status": "in", "note": "plus one"})
    s.add({"kind": "person", "name": "Ben", "status": "out"})
    cost(s, "Venue", "450")
    cost(s, "Cake", "75.25")
    s.stored({"kind": "cost", "label": "Hall", "linked": True})  # its transaction is gone
    s.add({"kind": "task", "title": "Pack the car"})  # no date
    s.add({"kind": "task", "title": "Book venue", "due": "2026-12-25", "done": True})
    s.add({"kind": "task", "title": "Send invites", "due": "2027-01-04"})
    s.add({"kind": "note", "text": "Gate code is on the fridge"})
    return s


def every_block_layout(s: Scene) -> Layout:
    ids = {i.data.label: str(i.id) for i in s.items if isinstance(i.data, MeasureData | CostData)}
    return Layout(
        blocks=(
            LayoutBlock(block="race", version=1, items=(ids["5 km time"],), heading="Race"),
            LayoutBlock(block="trend", version=1, items=(ids["Weight"],), heading="Weight"),
            LayoutBlock(block="fill", version=1, items=(ids["Invites"],), heading="Invites"),
            LayoutBlock(block="table", version=1, items=(), heading="Guests"),
            LayoutBlock(block="layers", version=1, items=(), heading="Money"),
            LayoutBlock(block="flags", version=1, items=(), heading="Next"),
            LayoutBlock(block="list", version=1, items=(), heading="Everything"),
            LayoutBlock(block="notes", version=1, items=(), heading="Notes"),
        )
    )


def test_a_whole_space_is_drawn_block_by_block_in_layout_order() -> None:
    s = full_scene()
    sp = with_layout(s.space, every_block_layout(s), s.items, NOW)
    out = render_space(sp, s.items, ctx())
    assert [b["block"] for b in out] == [
        "race",
        "trend",
        "fill",
        "table",
        "layers",
        "flags",
        "list",
        "notes",
    ]
    assert [b["heading"] for b in out][:3] == ["Race", "Weight", "Invites"]
    assert all(b["fellBackFrom"] is None for b in out)
    assert dict(out[3]["data"])["headline"] == fig("1 in", 1.0)


def test_a_saved_layout_still_draws_after_items_are_deleted() -> None:
    s = full_scene()
    sp = with_layout(s.space, every_block_layout(s), s.items, NOW)
    race_measure = s.items[0]
    gone = {race_measure.id, UUID(int=2), UUID(int=3)}
    left = [i for i in s.items if i.id not in gone]
    out = render_space(sp, left, ctx())
    assert [b["block"] for b in out] == [
        "trend",
        "fill",
        "table",
        "layers",
        "flags",
        "list",
        "notes",
    ]


def test_the_plain_layout_draws_a_list_and_notes_over_a_space_with_nothing_in_it() -> None:
    sp = Scene().space
    out = render_space(sp, [], ctx())
    assert [b["block"] for b in out] == ["list", "notes"]
    assert [b["heading"] for b in out] == ["Everything", "Notes"]


def test_rendering_is_deterministic_and_leaves_its_inputs_alone() -> None:
    s = full_scene()
    sp = with_layout(s.space, every_block_layout(s), s.items, NOW)
    before = list(s.items)
    assert render_space(sp, s.items, ctx()) == render_space(sp, s.items, ctx())
    assert s.items == before


def test_a_body_space_is_drawn_like_any_other() -> None:
    s = Scene(tracks_body=True)
    m = s.add({"kind": "measure", "label": "Weight", "unit": "number", "unit_label": "kg"})
    s.result(m, "72.4", "2026-12-15")
    assert s.data("trend", m)["points"][0]["value"] == fig("72.4 kg", 72.4)
    assert edit_space(s.space, s.items, NOW, tracks_body=False).tracks_body is False


# --- the shapes match types.ts ----------------------------------------------------------------


def _strip_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    return re.sub(r"//[^\n]*", "", src)


def _balanced(src: str, start: int) -> int:
    """The index after the brace that closes the one at ``start``."""
    depth = 0
    for i in range(start, len(src)):
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        if depth == 0:
            return i + 1
    raise AssertionError("unbalanced braces in types.ts")


def _fields(body: str) -> dict[str, Any]:
    """The field names of a TypeScript object type body, nested object types as nested dicts."""
    out: dict[str, Any] = {}
    depth, begin = 0, 0
    pieces: list[str] = []
    for i, ch in enumerate(body):
        if ch in "{[(":
            depth += 1
        elif ch in "}])":
            depth -= 1
        elif ch == ";" and depth == 0:
            pieces.append(body[begin:i])
            begin = i + 1
    pieces.append(body[begin:])
    for piece in (p.strip() for p in pieces):
        if not piece:
            continue
        name, _, kind = piece.partition(":")
        name = name.strip().rstrip("?")
        brace = kind.find("{")
        out[name] = _fields(kind[brace + 1 : _balanced(kind, brace) - 1]) if brace >= 0 else None
    return out


def ts_shape(name: str) -> dict[str, Any]:
    src = _strip_comments(TYPES_TS.read_text(encoding="utf-8"))
    match = re.search(rf"export type {name} = \{{", src)
    assert match, f"{name} is not in types.ts"
    start = match.end() - 1
    return _fields(src[start + 1 : _balanced(src, start) - 1])


def shape(value: Any) -> Any:
    """The key structure of data: a Figure collapses to None, as in types.ts where it is named."""
    if isinstance(value, dict):
        if set(value) == {"text", "value"}:
            return None
        return {k: shape(v) for k, v in value.items()}
    if isinstance(value, list) and value:
        first = shape(value[0])
        assert all(shape(v) == first for v in value), "rows differ in shape"
        return first
    return None


def agree(ts: Any, out: Any, where: str) -> None:
    """Every key types.ts names is in the data and the data has no other: at every depth."""
    if ts is None:
        assert out is None, f"{where}: types.ts has no fields here, the data has {out}"
        return
    assert isinstance(out, dict), f"{where}: types.ts has fields {sorted(ts)}, the data has none"
    assert set(ts) == set(out), f"{where}: types.ts {sorted(ts)} against data {sorted(out)}"
    for key in ts:
        agree(ts[key], out[key], f"{where}.{key}")


TYPE_OF = {
    "race": "RaceData",
    "trend": "TrendData",
    "fill": "FillData",
    "table": "TableData",
    "layers": "LayersData",
    "flags": "FlagsData",
    "list": "ListData",
    "notes": "NotesData",
}


def test_every_block_is_handed_exactly_the_fields_types_ts_declares() -> None:
    s = full_scene()
    sp = with_layout(s.space, every_block_layout(s), s.items, NOW)
    out = render_space(sp, s.items, ctx())
    assert len(out) == 8
    for rendered in out:
        name = rendered["block"]
        agree(ts_shape(TYPE_OF[name]), shape(rendered["data"]), name)
        assert set(rendered) == {"block", "version", "heading", "itemIds", "fellBackFrom", "data"}


def test_the_shape_check_sees_a_missing_or_extra_field() -> None:
    with pytest.raises(AssertionError):
        agree({"a": None, "b": None}, {"a": None}, "x")
    with pytest.raises(AssertionError):
        agree({"a": {"c": None}}, {"a": {"c": None, "d": None}}, "x")
    assert ts_shape("Figure") == {"text": None, "value": None}


def test_a_figure_is_text_and_a_number_and_nothing_else() -> None:
    s, m = race_scene()
    data = s.data("race", m)
    for f in (data["target"], data["start"], data["best"], data["marks"][0]["time"]):
        assert set(f) == {"text", "value"} and isinstance(f["text"], str)
        assert isinstance(f["value"], float)


def test_the_block_names_here_are_the_catalogue() -> None:
    assert set(TYPE_OF) == {b.value for b in BlockName}
