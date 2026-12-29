"""What a request gives a space draft to use: figures, dates and names (plan step 2.1).

Everything a draft says must be traceable to the user's words. Figures may be written many ways
and dates may be relative to today; what is not in the words must not be allowed."""

from datetime import date
from decimal import Decimal

import pytest

from nexus.agent.space_trace import (
    RequestFacts,
    date_mentions,
    dates_in,
    name_tokens,
    norm,
    numbers_in,
)

MON = date(2026, 9, 28)  # a Monday


def allows(text: str, *values: str | int) -> bool:
    found = numbers_in(text)
    return all(norm(v) in found for v in values)


# --- figures -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("a 5k race", (5, 5000)),
        ("budget of $1.2k", (1200, "1.2")),
        ("S$80k for the reno", (80000,)),
        ("a PB of 15:23", (923, 15, 23)),
        ("aiming for 1:45:00", (6300, 105, 1, 45)),
        ("a thousand dollars", (1000,)),
        ("twenty-four books", (24,)),
        ("two hundred and fifty guests", (250,)),
        ("1,200 on the venue", (1200,)),
        ("$2,500.50 in total", ("2500.5",)),
        ("a million views", (1_000_000,)),
        ("under 25 minutes", (25, 1500)),
        ("sub-25", (25, 1500)),
        ("1.5 hours a day", ("1.5", 5400, 90)),
        ("8 miles on Sunday", (8, "12.87", 13)),
        ("a half marathon in May", ("21.0975", 21)),
        ("my first marathon", ("42.195", 42)),
        ("twice a week", (2,)),
        ("a dozen eggs", (12,)),
        ("3rd of October", (3,)),
        ("2.5m views", (2_500_000, "2.5")),
    ],
)
def test_figures_are_read_however_they_are_written(
    text: str, values: tuple[str | int, ...]
) -> None:
    assert allows(text, *values), (text, sorted(numbers_in(text)))


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("a 5k race", (6000, 10)),
        ("budget of $1.2k", (1300, 12000)),
        ("a PB of 15:23", (924, 1500)),
        ("5k and 2k", (7000, 7)),  # no sums
        ("twenty-four books", (25, 2024)),
        ("24 books a year", (2, 288)),  # no rates worked out
        ("a thousand dollars", (10000,)),
        ("sub-25", (45,)),
        ("a 320 page novel", (320 * 2,)),
        ("no figures at all", (1, 5, 100)),
    ],
)
def test_figures_the_words_do_not_give_are_not_allowed(
    text: str, values: tuple[str | int, ...]
) -> None:
    for value in values:
        assert not allows(text, value), (text, value)


def test_words_that_are_not_numbers_give_none() -> None:
    assert numbers_in("track my reading and keep it up") == frozenset()
    assert numbers_in("") == frozenset()


def test_a_figure_is_compared_to_four_places() -> None:
    assert norm(Decimal("21.10")) == norm("21.1")
    assert norm(21.0975) in numbers_in("a half marathon")


# --- dates -------------------------------------------------------------------------------------


def one(text: str, today: date = MON) -> set[date]:
    return set(dates_in(text, today))


def test_a_weekday_is_the_next_one_after_today() -> None:
    assert date(2026, 10, 2) in one("dinner on Friday")
    assert date(2026, 10, 3) in one("bbq sat")
    assert date(2026, 10, 6) in one("next Tuesday")  # the Tuesday after the coming one
    assert date(2026, 9, 29) in one("next Tuesday")
    assert date(2026, 9, 25) in one("last Friday")


def test_the_same_weekday_means_today_or_a_week_on() -> None:
    friday = date(2026, 10, 2)
    assert one("by Friday", friday) == {friday, date(2026, 10, 9)}
    assert one("this Friday", friday) == {friday}


@pytest.mark.parametrize(
    ("text", "today", "want"),
    [
        ("in a month", date(2026, 9, 28), date(2026, 10, 28)),
        ("in a month", date(2027, 1, 31), date(2027, 2, 28)),  # no 31 February
        ("in a month", date(2028, 1, 31), date(2028, 2, 29)),  # a leap year
        ("in 6 weeks", MON, date(2026, 11, 9)),
        ("in six weeks' time", MON, date(2026, 11, 9)),
        ("3 months from now", MON, date(2026, 12, 28)),
        ("in 10 days", MON, date(2026, 10, 8)),
        ("in a year", MON, date(2027, 9, 28)),
        ("within the next 2 months", MON, date(2026, 11, 28)),
        ("tomorrow", MON, date(2026, 9, 29)),
        ("day after tomorrow", MON, date(2026, 9, 30)),
        ("yesterday", MON, date(2026, 9, 27)),
        ("2 weeks ago", MON, date(2026, 9, 14)),
        ("next month", date(2026, 12, 15), date(2027, 1, 15)),
        ("next week", MON, date(2026, 10, 5)),
        ("end of the month", MON, date(2026, 9, 30)),
        ("end of next month", MON, date(2026, 10, 31)),
        ("by the end of the year", MON, date(2026, 12, 31)),
        ("end of next year", MON, date(2027, 12, 31)),
        ("this year", MON, date(2026, 12, 31)),
        ("end of March", MON, date(2027, 3, 31)),
        ("mid-June", MON, date(2027, 6, 15)),
        ("by Christmas", MON, date(2026, 12, 25)),
        ("by xmas", MON, date(2026, 12, 25)),
        ("this weekend", MON, date(2026, 10, 3)),
        ("this weekend", MON, date(2026, 10, 4)),
    ],
)
def test_relative_dates_are_worked_out_from_today(text: str, today: date, want: date) -> None:
    assert want in one(text, today), (text, sorted(one(text, today)))


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("on 15 December", date(2026, 12, 15)),
        ("by 15 Dec", date(2026, 12, 15)),
        ("Dec 15th", date(2026, 12, 15)),
        ("15 January", date(2027, 1, 15)),  # already past this year: the next one
        ("15 Jan 2028", date(2028, 1, 15)),
        ("2027-03-15", date(2027, 3, 15)),
        ("the 3rd of October", date(2026, 10, 3)),
        ("29 Feb 2028", date(2028, 2, 29)),
        ("28/09", date(2026, 9, 28)),  # today
        ("6/12", date(2026, 12, 6)),
        ("6/12", date(2027, 6, 12)),  # either way round
        ("Oct 1", date(2026, 10, 1)),
    ],
)
def test_written_dates_take_the_next_year_when_none_is_given(text: str, want: date) -> None:
    assert want in one(text), (text, sorted(one(text)))


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("on 15 December", (date(2026, 12, 14), date(2026, 12, 16), date(2027, 12, 15))),
        ("on Friday", (date(2026, 10, 9), date(2026, 10, 3))),
        ("in a month", (date(2026, 10, 27), date(2026, 10, 29))),
        ("track my reading", (date(2026, 9, 28), date(2026, 12, 31))),
        ("29 Feb 2027", (date(2027, 2, 28), date(2027, 3, 1))),
        ("I may be late", (date(2027, 5, 1),)),  # "may" the verb is not a month
        ("the March 2027 deadline", (date(2027, 3, 15),)),
    ],
)
def test_dates_the_words_do_not_give_are_not_allowed(text: str, values: tuple[date, ...]) -> None:
    for value in values:
        assert value not in one(text), (text, value)


def test_a_month_on_its_own_is_its_first_and_last_day_only() -> None:
    assert one("sometime in March") == {date(2027, 3, 1), date(2027, 3, 31)}
    assert one("in May") == {date(2027, 5, 1), date(2027, 5, 31)}


def test_the_phrases_come_with_their_dates_for_the_model() -> None:
    mentions = date_mentions("dinner on Friday, invites in a month", MON)
    assert {m.phrase for m in mentions} == {"friday", "in a month"}
    facts = RequestFacts.of("dinner on Friday", MON)
    assert facts.date_hint() == "'friday' = 2026-10-02"
    assert RequestFacts.of("no dates here", MON).date_hint() == ""


# --- names and the facts of a request ----------------------------------------------------------


def test_a_name_must_be_in_the_request() -> None:
    facts = RequestFacts.of("Guests: Mei, Tom and Aunt Lin. Priya maybe", MON)
    assert facts.has_name("Mei") == []
    assert facts.has_name("Aunt Lin") == []
    assert facts.has_name("Jason") == ["jason"]
    assert facts.has_name("Mei and Jason") == ["jason"]
    assert facts.has_name("priya") == []  # a lower case name is checked whole


def test_names_ignore_accents_and_case() -> None:
    facts = RequestFacts.of("Dinner with JOSÉ and zoë", MON)
    assert facts.has_name("Jose") == [] and facts.has_name("Zoe") == []


def test_sentence_case_titles_skip_their_first_word_only() -> None:
    assert name_tokens("Book the venue", skip_first=True) == []
    assert name_tokens("Call Priya about the venue", skip_first=True) == ["priya"]
    assert name_tokens("Book Caterer", skip_first=True) == ["caterer"]
    assert name_tokens("Friday drinks with Sam", skip_first=True) == ["sam"]  # a weekday is fine


def test_digits_in_a_title_must_be_in_the_request() -> None:
    facts = RequestFacts.of("sub 25 5k by dec", MON)
    assert facts.digits_ok("Sub-25 5k") == []
    assert facts.digits_ok("Run 10k") == ["10k"]
    assert facts.digits_ok("Books read") == []
    assert RequestFacts.of("PB 15:23", MON).digits_ok("15:23 goal") == []
