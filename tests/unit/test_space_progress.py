"""Will I make it, and is it over (ADR 0009, ``domain/space_progress.py``): the pace sentence and
the finish, worked out from a space's own items. Every rule has a case that says nothing and a
case that speaks, because a sentence that appears too soon is worse than none. Names and figures
are made up."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest

from nexus.domain.blocks import Look
from nexus.domain.ledger import UserId
from nexus.domain.money import Money
from nexus.domain.space_blocks import RenderContext
from nexus.domain.space_progress import Finish, Progress, progress
from nexus.domain.spaces import (
    Item,
    ItemId,
    Space,
    archive,
    edit_space,
    new_item,
    new_space,
    parse_item,
    with_layout,
)

NOW = datetime(2027, 1, 1, 9, 0, tzinfo=UTC)
TODAY = date(2027, 1, 10)
USER = UserId(UUID("11111111-1111-1111-1111-111111111111"))


def day(offset: int) -> str:
    """An ISO day ``offset`` days from the first of January 2027 (so day(9) is TODAY)."""
    return (date(2027, 1, 1) + timedelta(days=offset)).isoformat()


class Scene:
    def __init__(self, goal: str | None = "2027-02-21", **space: Any) -> None:
        self.space: Space = new_space(
            user_id=USER,
            title="Spring goal",
            look=Look.TRACK,
            now=NOW,
            goal_date=date.fromisoformat(goal) if goal else None,
            **space,
        )
        self.items: list[Item] = []

    def add(self, raw: dict[str, Any], *, at: datetime = NOW) -> Item:
        item = new_item(
            self.space, self.items, parse_item(raw), at, id=ItemId(UUID(int=len(self.items) + 1))
        )
        self.items.append(item)
        return item

    def measure(self, **kw: Any) -> Item:
        raw = {
            "kind": "measure",
            "label": "Books",
            "unit": "count",
            "target": "50",
            "adds_up": True,
        }
        merged = {**raw, **kw}
        if merged["unit"] in ("distance_time", "number"):
            merged.pop("adds_up", None)  # only a count or an amount says whether it adds up
        return self.add(merged)

    def results(self, measure: Item, *pairs: tuple[int, str]) -> None:
        for offset, value in pairs:
            self.add(
                {
                    "kind": "result",
                    "measure_id": str(measure.id),
                    "value": value,
                    "on": day(offset),
                }
            )

    def at(
        self, today: date = TODAY, *, hidden: bool = False, ledger: dict[UUID, Money] | None = None
    ) -> Progress:
        ctx = RenderContext(today=today, zone=UTC, home_currency="SGD", ledger=ledger or {})
        return progress(self.space, self.items, ctx, numbers_hidden=hidden)

    def pace(self, today: date = TODAY, **kw: Any) -> str | None:
        return self.at(today, **kw).pace


def finish_of(scene: Scene) -> Finish:
    found = scene.at().finish
    assert found is not None
    return found


# --- pace: results that add up ----------------------------------------------------------------

# Books, target 40: 5 on 1 Jan, 6 on 5 Jan, 4 on 9 Jan. By 10 Jan the total is 15 and counting
# began at 5, so the rate is (15 - 5) / 9 days; the 25 still to go take 22.5, so 23 more days:
# 2 Feb.


def adding(goal: str | None = "2027-02-21", **kw: Any) -> Scene:
    s = Scene(goal)
    book = s.measure(**{"target": "40", **kw})
    s.results(book, (0, "5"), (4, "6"), (8, "4"))
    return s


def test_a_total_that_adds_up_says_the_day_the_target_is_reached_and_how_early() -> None:
    assert adding().pace() == "At this pace you reach 40 around 2 Feb, 19 days before your date."


def test_reaching_it_on_the_goal_date_says_so() -> None:
    assert adding("2027-02-02").pace() == "At this pace you reach 40 around 2 Feb, on your date."


def test_one_day_before_is_singular() -> None:
    assert adding("2027-02-03").pace() == (
        "At this pace you reach 40 around 2 Feb, 1 day before your date."
    )


def test_a_goal_before_the_target_says_where_the_pace_puts_the_figure_rounded_down() -> None:
    # 21 days left: 15 + 10/9 * 21 = 38.3, which is 96% of 40, and never rounded up.
    assert adding("2027-01-31").pace() == "At this pace you'd be at about 38 of 40 by 31 Jan."


def test_a_pace_that_would_end_under_three_quarters_of_the_way_says_nothing() -> None:
    # 12 days left: 15 + 10/9 * 12 = 28.3 of 40 is 71%, under the three quarters worth saying.
    assert adding("2027-01-22").pace() is None
    assert adding("2027-01-23").pace() is None  # 13 days: 29.4 is 73.6%
    assert adding("2027-01-24").pace() == "At this pace you'd be at about 30 of 40 by 24 Jan."


def test_the_year_is_named_when_it_is_not_this_one() -> None:
    s = Scene("2028-02-01")
    book = s.measure(target="40")
    s.results(book, (350, "10"), (354, "11"), (358, "10"))  # 17, 21 and 25 Dec
    # 21 more than the first day's 10, in 10 days to 27 Dec: 2.1 a day, so 9 to go is 5 days.
    assert s.pace(date(2027, 12, 27)) == (
        "At this pace you reach 40 around 1 Jan 2028, 31 days before your date."
    )


def test_money_that_adds_up_carries_its_currency() -> None:
    s = Scene("2027-02-21")
    saved = s.measure(label="Saved", unit="amount", currency="SGD", target="1000")
    s.results(saved, (0, "100"), (4, "150"), (8, "100"))
    # 350 so far, 250 of it since the first day: 27.77 a day, so the 650 left takes 24 days.
    assert s.pace() == (
        "At this pace you reach 1,000.00 SGD around 3 Feb, 18 days before your date."
    )


def test_the_first_day_may_hold_several_results() -> None:
    s = Scene()
    book = s.measure(target="40")
    s.results(book, (0, "3"), (0, "2"), (4, "6"), (8, "4"))
    assert s.pace() == "At this pace you reach 40 around 2 Feb, 19 days before your date."


# --- pace: results that stand alone -----------------------------------------------------------


def test_a_best_count_follows_a_line_through_the_results() -> None:
    s = Scene()
    pushups = s.measure(label="Push-ups", target="40", adds_up=False)
    s.results(pushups, (0, "10"), (4, "14"), (8, "18"))  # one a day: 40 is day 30, 31 Jan
    assert s.pace() == "At this pace you reach 40 around 31 Jan, 21 days before your date."


def test_one_odd_day_does_not_turn_the_line() -> None:
    s = Scene()
    pushups = s.measure(label="Push-ups", target="40", adds_up=False)
    s.results(pushups, (0, "10"), (2, "12"), (4, "5"), (6, "16"), (8, "18"))
    assert s.pace() == "At this pace you reach 40 around 31 Jan, 21 days before your date."


def run_scene(goal: str, target: str = "1000") -> Scene:
    s = Scene(goal)
    run = s.measure(label="5 km", unit="distance_time", distance_m=5000, target=target)
    s.results(run, (0, "1500"), (4, "1440"), (8, "1380"))  # 15 s a day: 1500 - 15 * day
    return s


def test_a_time_that_is_coming_down_reads_as_a_clock() -> None:
    # 1200 is day 20, 21 Jan.
    assert run_scene("2027-02-21", "1200").pace() == (
        "At this pace you reach 20:00 around 21 Jan, 31 days before your date."
    )


def test_a_time_short_of_its_target_on_the_goal_date_is_rounded_up_and_said_against_it() -> None:
    # 1000 is day 34 (4 Feb); on 31 Jan (day 30) the line is 1050, 90% of the way from 1500.
    assert run_scene("2027-01-31").pace() == (
        "At this pace you'd be at about 17:30 by 31 Jan, against your target of 16:40."
    )


def test_a_time_under_three_quarters_of_the_way_says_nothing() -> None:
    # On 20 Jan (day 19) the line is 1215: 57% of the way from 1500 to 1000.
    assert run_scene("2027-01-20").pace() is None


def test_a_plain_number_that_has_a_direction_and_a_unit() -> None:
    s = Scene("2027-02-21")
    weight = s.measure(
        label="Weight", unit="number", unit_label="kg", better="lower", target="70", adds_up=None
    )
    s.results(weight, (0, "78"), (4, "77"), (8, "76"))  # a quarter a day: 70 is day 32, 2 Feb
    assert s.pace() == "At this pace you reach 70 kg around 2 Feb, 19 days before your date."


def test_a_number_short_of_its_target_is_rounded_the_cautious_way() -> None:
    s = Scene("2027-01-31")
    weight = s.measure(
        label="Weight", unit="number", unit_label="kg", better="lower", target="70", adds_up=None
    )
    s.results(weight, (0, "78"), (4, "77"), (8, "76.2"))
    # 0.225 a day: on day 30 the line is 71.25, which is shown as 71.3 and never as 71.2.
    assert s.pace() == (
        "At this pace you'd be at about 71.3 kg by 31 Jan, against your target of 70 kg."
    )


def test_the_figure_never_reads_better_than_the_best_so_far() -> None:
    s = Scene("2027-01-31")
    score = s.measure(label="Score", unit="number", better="higher", target="32", adds_up=None)
    s.results(score, (0, "20"), (4, "30"), (8, "22"), (9, "22"))
    # The line is flat enough to end at 24.4 on 31 Jan, but 30 was reached: 30 is where it stands.
    assert s.pace() == "At this pace you'd be at about 30 by 31 Jan, against your target of 32."


# --- pace: when to say nothing ----------------------------------------------------------------


def test_one_result_says_nothing() -> None:
    s = Scene()
    book = s.measure()
    s.results(book, (8, "5"))
    assert s.pace() is None


def test_two_results_say_nothing() -> None:
    s = Scene()
    book = s.measure()
    s.results(book, (0, "5"), (8, "5"))
    assert s.pace() is None


def test_three_results_on_one_day_say_nothing() -> None:
    s = Scene()
    book = s.measure()
    s.results(book, (8, "5"), (8, "4"), (8, "3"))
    assert s.pace() is None


def test_three_results_on_two_days_say_nothing() -> None:
    s = Scene()
    book = s.measure()
    s.results(book, (0, "5"), (8, "4"), (8, "3"))
    assert s.pace() is None


def test_results_within_a_week_say_nothing() -> None:
    s = Scene()
    book = s.measure(target="40")
    s.results(book, (3, "5"), (6, "4"), (9, "6"))  # 6 days apart
    assert s.pace() is None


def test_exactly_a_week_is_enough() -> None:
    s = Scene()
    book = s.measure(target="40")
    s.results(book, (2, "5"), (5, "4"), (9, "6"))  # 7 days apart
    assert s.pace() is not None


def test_a_latest_result_more_than_ten_days_old_is_stale() -> None:
    s = adding()
    assert s.pace(date(2027, 1, 19)) is not None  # the latest, 9 Jan, is 10 days old: still fine
    assert s.pace(date(2027, 1, 20)) is None  # 11 days: stale


def test_results_dated_after_today_are_not_evidence() -> None:
    s = Scene()
    book = s.measure(target="40")
    s.results(book, (0, "5"), (4, "6"), (20, "4"))
    assert s.pace() is None


def test_flat_results_say_nothing() -> None:
    s = Scene()
    pushups = s.measure(label="Push-ups", target="40", adds_up=False)
    s.results(pushups, (0, "20"), (4, "20"), (8, "20"))
    assert s.pace() is None


def test_results_going_the_wrong_way_say_nothing() -> None:
    s = Scene()
    pushups = s.measure(label="Push-ups", target="40", adds_up=False)
    s.results(pushups, (0, "20"), (4, "18"), (8, "15"))
    assert s.pace() is None
    slower = Scene()
    run = slower.measure(label="5 km", unit="distance_time", distance_m=5000, target="1200")
    slower.results(run, (0, "1300"), (4, "1350"), (8, "1400"))
    assert slower.pace() is None


def test_a_total_that_did_not_grow_after_the_first_day_says_nothing() -> None:
    s = Scene()
    book = s.measure(target="40")
    s.results(book, (0, "5"), (4, "0"), (8, "0"))
    assert s.pace() is None


def test_a_target_already_met_says_nothing() -> None:
    s = Scene()
    book = s.measure(target="12")
    s.results(book, (0, "5"), (4, "6"), (8, "4"))
    assert s.pace() is None
    quick = Scene()
    run = quick.measure(label="5 km", unit="distance_time", distance_m=5000, target="1450")
    quick.results(run, (0, "1500"), (4, "1440"), (8, "1500"))  # the best, 1440, is under 1450
    assert quick.pace() is None


def test_a_line_already_past_the_target_with_no_result_there_says_nothing() -> None:
    s = Scene()
    score = s.measure(label="Score", unit="number", better="higher", target="30", adds_up=None)
    s.results(score, (0, "10"), (4, "20"), (8, "29.9"))
    # The best is 29.9, short of 30; the line is past 30 by today, which proves nothing.
    assert s.pace() is None


def test_no_goal_date_says_nothing() -> None:
    assert adding(None).pace() is None


@pytest.mark.parametrize("goal", ["2027-01-10", "2027-01-09", "2027-01-05"])
def test_a_goal_today_or_gone_says_nothing(goal: str) -> None:
    assert adding(goal).pace() is None


def test_tomorrow_is_still_ahead() -> None:
    assert adding("2027-01-11").pace() is None  # about 16 of 40: nothing worth saying
    near = Scene("2027-01-11")
    book = near.measure(target="17")
    near.results(book, (0, "5"), (4, "6"), (8, "4"))
    assert near.pace() == "At this pace you'd be at about 16 of 17 by 11 Jan."


def test_an_archived_space_says_nothing() -> None:
    s = adding()
    s.space = archive(s.space, NOW)
    assert s.pace() is None


def test_a_number_with_no_better_direction_says_nothing() -> None:
    s = Scene()
    mood = s.measure(label="Score", unit="number", target="9", adds_up=None)
    s.results(mood, (0, "3"), (4, "5"), (8, "7"))
    assert s.pace() is None


def test_a_measure_with_no_target_says_nothing() -> None:
    s = Scene()
    book = s.measure(target=None)
    s.results(book, (0, "5"), (4, "6"), (8, "4"))
    assert s.pace() is None


def test_nothing_is_projected_further_than_three_times_the_days_gone_by() -> None:
    # Nine days of results: 27 days ahead at most. Reaching 40 takes 23, 50 takes 32.
    assert adding("2027-04-01").pace() is not None
    assert adding("2027-04-01", target="50").pace() is None
    # Nor a goal date that far away, when the target is not reached by then.
    assert adding("2027-09-01", target="400").pace() is None


# --- pace: which measure -----------------------------------------------------------------------


def two_measures() -> tuple[Scene, Item, Item]:
    s = Scene()
    books = s.measure(label="Books", target="40")
    poems = s.measure(label="Poems", target="40", adds_up=False)
    s.results(books, (0, "5"), (4, "6"), (8, "4"))
    s.results(poems, (0, "10"), (4, "14"), (8, "18"))
    return s, books, poems


def test_the_measure_the_earliest_block_shows_decides() -> None:
    s, books, poems = two_measures()
    assert s.pace() == "Books: at this pace you reach 40 around 2 Feb, 19 days before your date."
    layout = {
        "blocks": [
            {"block": "trend", "version": 1, "items": [str(poems.id)], "heading": "Poems"},
            {"block": "fill", "version": 1, "items": [str(books.id)], "heading": "Books"},
        ]
    }
    s.space = with_layout(s.space, layout, s.items, NOW)
    assert s.pace() == "Poems: at this pace you reach 40 around 31 Jan, 21 days before your date."


def test_a_measure_already_reached_is_passed_over_for_the_next() -> None:
    s = Scene()
    books = s.measure(label="Books", target="5")
    poems = s.measure(label="Poems", target="40", adds_up=False)
    s.results(books, (0, "5"))
    s.results(poems, (0, "10"), (4, "14"), (8, "18"))
    assert s.pace() == "Poems: at this pace you reach 40 around 31 Jan, 21 days before your date."


def test_the_first_measure_decides_even_when_it_has_too_little_to_say() -> None:
    s = Scene()
    s.measure(label="Books", target="40")
    poems = s.measure(label="Poems", target="40", adds_up=False)
    s.results(poems, (0, "10"), (4, "14"), (8, "18"))
    assert s.pace() is None


# --- pace: numbers-free ------------------------------------------------------------------------


def test_a_space_that_tracks_the_body_says_nothing_in_numbers_free_mode() -> None:
    s = Scene(tracks_body=True)
    weight = s.measure(
        label="Weight", unit="number", unit_label="kg", better="lower", target="70", adds_up=None
    )
    s.results(weight, (0, "78"), (4, "77"), (8, "76"))
    assert s.pace(hidden=False) is not None
    assert s.pace(hidden=True) is None


def test_numbers_free_mode_leaves_other_spaces_alone() -> None:
    assert adding().pace(hidden=True) is not None


# --- finish: reached --------------------------------------------------------------------------


def test_every_target_met_is_done_and_says_how_early() -> None:
    s = Scene("2027-01-15")
    book = s.measure(target="10")
    s.results(book, (0, "5"), (4, "6"))  # 11 on 5 Jan, five days early... goal is 15 Jan: 10 early
    done = s.at().finish
    assert done is not None
    assert (done.state, done.title, done.ask, done.recap) == (
        "reached",
        "Target reached, 10 days early",
        False,
        None,
    )
    assert done.measure_id == str(book.id)


def test_done_is_counted_from_the_day_the_target_was_first_met() -> None:
    s = Scene("2027-01-15")
    book = s.measure(target="10")
    s.results(book, (0, "5"), (4, "6"), (7, "20"))
    assert s.at().finish is not None
    assert finish_of(s).title == "Target reached, 10 days early"


def test_one_day_early_is_singular_and_the_day_itself_is_on_the_day() -> None:
    one = Scene("2027-01-06")
    book = one.measure(target="10")
    one.results(book, (0, "5"), (4, "6"))
    assert finish_of(one).title == "Target reached, 1 day early"
    same = Scene("2027-01-05")
    book = same.measure(target="10")
    same.results(book, (0, "5"), (4, "6"))
    assert finish_of(same).title == "Target reached on the day"


def test_done_after_the_date_is_named_by_its_day_in_neutral_words() -> None:
    s = Scene("2027-01-03")
    book = s.measure(target="10")
    s.results(book, (0, "5"), (4, "6"))
    done = s.at().finish
    assert done is not None
    assert (done.state, done.title) == ("reached", "Target reached on Tue 5 Jan")


def test_done_with_no_goal_date_is_named_by_its_day() -> None:
    s = Scene(None)
    book = s.measure(target="10")
    s.results(book, (0, "5"), (4, "6"))
    assert finish_of(s).title == "Target reached on Tue 5 Jan"


def test_done_with_several_targets_waits_for_the_last_and_counts_from_it() -> None:
    s = Scene("2027-01-15")
    books = s.measure(label="Books", target="10")
    poems = s.measure(label="Poems", target="40", adds_up=False)
    s.results(books, (0, "10"))
    assert s.at().finish is None
    s.results(poems, (6, "41"))
    done = s.at().finish
    assert done is not None
    assert done.title == "Targets reached, 8 days early"  # the poems, on 7 Jan
    assert done.measure_id == str(books.id)


def test_a_time_target_met_by_the_best_result_is_done() -> None:
    s = Scene("2027-01-15")
    run = s.measure(label="5 km", unit="distance_time", distance_m=5000, target="1200")
    s.results(run, (0, "1500"), (4, "1190"), (8, "1300"))  # the best counts, not the latest
    assert finish_of(s).title == "Target reached, 10 days early"


def test_an_empty_measure_with_a_lower_target_is_not_done() -> None:
    s = Scene("2027-01-15")
    s.measure(label="5 km", unit="distance_time", distance_m=5000, target="1200")
    assert s.at().finish is None


def test_a_measure_with_no_direction_cannot_be_reached() -> None:
    s = Scene("2027-01-15")
    mood = s.measure(label="Score", unit="number", target="9", adds_up=None)
    s.results(mood, (0, "10"))
    assert s.at().finish is None


def test_done_has_no_pace_beside_it() -> None:
    s = Scene("2027-01-15")
    book = s.measure(target="10")
    s.results(book, (0, "5"), (4, "6"), (8, "4"))
    got = s.at()
    assert got.pace is None and got.finish is not None


def test_a_new_target_takes_it_back_and_a_deleted_result_does_too() -> None:
    s = Scene("2027-01-15")
    book = s.measure(target="10")
    s.results(book, (0, "5"), (4, "6"))
    assert s.at().finish is not None
    s.items[0] = Item(
        s.items[0].id,
        s.space.id,
        0,
        parse_item(
            {"kind": "measure", "label": "Books", "unit": "count", "target": "30", "adds_up": True}
        ),
        NOW,
        NOW,
    )
    assert s.at().finish is None


def test_done_stays_after_the_date_has_passed() -> None:
    s = Scene("2027-01-15")
    book = s.measure(target="10")
    s.results(book, (0, "5"), (4, "6"))
    got = s.at(date(2027, 3, 1)).finish
    assert got is not None and got.state == "reached"


def test_an_archived_space_has_no_finish() -> None:
    s = Scene("2027-01-15")
    book = s.measure(target="10")
    s.results(book, (0, "5"), (4, "6"))
    s.space = archive(s.space, NOW)
    assert s.at() == Progress(None, None)


# --- finish: the date passed -------------------------------------------------------------------


def test_a_passed_date_with_the_target_missed_recaps_the_best_and_asks() -> None:
    s = Scene("2027-01-05")
    pushups = s.measure(label="Push-ups", target="50", adds_up=False)
    s.results(pushups, (0, "30"), (2, "48"), (3, "44"))
    done = s.at().finish
    assert done is not None
    assert (done.state, done.title, done.recap, done.ask, done.measure_id) == (
        "passed",
        "The date has passed",
        "Best 48 of 50.",
        True,
        None,
    )


def test_the_recap_names_each_measure_when_there_are_two_and_stops_at_three_facts() -> None:
    s = Scene("2027-01-05", budget=Money.of(Decimal(1000), "SGD"))
    book = s.measure(label="Books", target="50")
    run = s.measure(label="5 km", unit="distance_time", distance_m=5000, target="1200")
    s.results(book, (0, "20"), (3, "18"))
    s.results(run, (0, "1300"), (3, "1250"))
    s.add({"kind": "task", "title": "Book the hall", "done": True})
    done = s.at().finish
    assert done is not None
    assert done.recap == "Books: 38 of 50; 5 km: best 20:50, target 20:00; 1 of 1 task done."


def test_a_party_with_no_targets_gets_a_neutral_recap_of_what_it_holds() -> None:
    s = Scene("2027-01-05", budget=Money.of(Decimal(1000), "SGD"))
    for n, done in enumerate([True] * 8 + [False]):
        s.add({"kind": "task", "title": f"Task {n}", "done": done})
    transaction = UUID(int=900)
    s.add({"kind": "cost", "label": "Venue", "linked": True, "transaction_id": str(transaction)})
    s.add({"kind": "person", "name": "Sam", "status": "in"})
    got = s.at(ledger={transaction: Money.of(Decimal(940), "SGD")}).finish
    assert got is not None
    assert got.state == "passed" and got.measure_id is None
    assert got.recap == "8 of 9 tasks done; 940.00 of 1,000.00 SGD spent."  # guests: not known


def test_spent_without_a_budget_is_just_what_was_spent() -> None:
    s = Scene("2027-01-05")
    transaction = UUID(int=900)
    s.add({"kind": "cost", "label": "Venue", "linked": True, "transaction_id": str(transaction)})
    got = s.at(ledger={transaction: Money.of(Decimal(940), "SGD")}).finish
    assert got is not None and got.recap == "940.00 SGD spent."


def test_one_task_is_a_task_not_tasks() -> None:
    s = Scene("2027-01-05")
    s.add({"kind": "task", "title": "Book the hall", "done": True})
    got = s.at().finish
    assert got is not None and got.recap == "1 of 1 task done."


def test_a_passed_date_with_nothing_to_recap_still_asks() -> None:
    got = Scene("2027-01-05").at().finish
    assert got is not None
    assert (got.state, got.recap, got.ask) == ("passed", None, True)


def test_planned_costs_are_not_spent() -> None:
    s = Scene("2027-01-05")
    s.add({"kind": "cost", "label": "Cake", "amount": "40", "currency": "SGD"})
    got = s.at().finish
    assert got is not None and got.recap is None


def test_a_note_made_on_or_after_the_goal_date_ends_the_question() -> None:
    s = Scene("2027-01-05")
    s.add({"kind": "note", "text": "Booked the hall"}, at=datetime(2027, 1, 4, 20, 0, tzinfo=UTC))
    assert finish_of(s).ask is True
    s.add({"kind": "note", "text": "It went well"}, at=datetime(2027, 1, 5, 0, 5, tzinfo=UTC))
    got = s.at().finish
    assert got is not None and got.ask is False and got.state == "passed"


def test_the_note_day_is_the_users_own_day() -> None:
    from zoneinfo import ZoneInfo

    s = Scene("2027-01-05")
    s.add({"kind": "note", "text": "Late"}, at=datetime(2027, 1, 4, 18, 0, tzinfo=UTC))
    ctx = RenderContext(
        today=TODAY, zone=ZoneInfo("Asia/Singapore"), home_currency="SGD", ledger={}
    )
    # 02:00 on the fifth in Singapore: after the date began there.
    got = progress(s.space, s.items, ctx).finish
    assert got is not None and got.ask is False


def test_the_goal_day_itself_is_not_passed() -> None:
    s = Scene("2027-01-10")
    assert s.at().finish is None
    assert s.at(date(2027, 1, 11)).finish is not None


def test_no_goal_date_and_no_target_has_no_finish() -> None:
    s = Scene(None)
    s.add({"kind": "task", "title": "Book the hall"})
    assert s.at() == Progress(None, None)


def test_the_date_changed_to_a_later_one_takes_the_finish_away() -> None:
    s = Scene("2027-01-05")
    assert s.at().finish is not None
    s.space = edit_space(s.space, s.items, NOW, goal_date=date(2027, 2, 1))
    assert s.at().finish is None


def test_a_passed_space_has_no_pace() -> None:
    s = adding("2027-01-05")
    got = s.at()
    assert got.pace is None and got.finish is not None


def test_a_passed_space_that_tracks_the_body_has_no_recap_in_numbers_free_mode() -> None:
    s = Scene("2027-01-05", tracks_body=True)
    weight = s.measure(
        label="Weight", unit="number", unit_label="kg", better="lower", target="70", adds_up=None
    )
    s.results(weight, (0, "78"), (4, "77"))
    assert finish_of(s).recap == "Lowest 77 kg, target 70 kg."
    hidden = s.at(hidden=True).finish
    assert hidden is not None and hidden.recap is None and hidden.ask is True
