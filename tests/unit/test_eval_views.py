"""The views and speech figures (ADR 0002, decision 10): expected views on cases, the
metrics on hand-built turns, and the spoken checks' number reading. No model calls."""

import json
from decimal import Decimal as D
from pathlib import Path

import pytest

from nexus.agent.views import CATALOG, ViewKind, ViewStatus
from nexus.evals import compare, view_metrics
from nexus.evals.__main__ import _as_json, _listing, _results_json, main
from nexus.evals.cases import CASES, Call, Case, Turn, expected_views, is_spoken
from nexus.evals.checks import (
    Figure,
    SpokenBrief,
    SpokenGrounded,
    figures,
    said_as,
    sentences,
    ungrounded,
    words,
)
from nexus.evals.runner import CaseResult, Summary, TurnLog
from nexus.evals.view_metrics import TurnViews, by_round, score, spread

OUTLOOK = ViewKind.MONTH_OUTLOOK.value
BUDGETS = ViewKind.BUDGETS.value
LEDGER = ViewKind.TRANSACTIONS.value
TRIP = ViewKind.TRIP_BUDGET.value


def _tv(expected: set[str] | None, actual: set[str] = set(), **kw: object) -> TurnViews:  # noqa: B006
    return TurnViews(
        expected=None if expected is None else frozenset(expected),
        actual=frozenset(actual),
        **kw,  # type: ignore[arg-type]
    )


# --- labels -------------------------------------------------------------------------------


def test_views_come_from_the_expected_tools_when_not_stated() -> None:
    case = Case("c", "views", (Turn("hi"),), calls=(Call("month_outlook"),))
    assert expected_views(case) == [frozenset({OUTLOOK})]
    both = Case("c", "views", (Turn("hi"),), calls=(Call("trip_status"), Call("query_ledger")))
    assert expected_views(both) == [frozenset({TRIP, LEDGER})]


def test_a_case_whose_tools_open_nothing_expects_silence() -> None:
    case = Case("c", "x", (Turn("2+2"),), calls=(Call("calculate"),))
    assert expected_views(case) == [frozenset()]
    write = Case("c", "x", (Turn("log coffee 5.50"),), calls=(Call("log_expense"),))
    assert expected_views(write) == [frozenset()]


def test_a_case_with_no_tools_and_no_label_is_unscored() -> None:
    assert expected_views(Case("c", "x", (Turn("hi"),), unchanged=True)) == [None]


def test_used_counts_only_for_a_one_turn_case() -> None:
    one = Case("c", "x", (Turn("a"),), used=("list_budgets",))
    assert expected_views(one) == [frozenset({BUDGETS})]
    two = Case("c", "x", (Turn("a"), Turn("b")), used=("list_budgets",))
    assert expected_views(two) == [None, None]


def test_stated_views_win_and_empty_means_silence() -> None:
    case = Case("c", "x", (Turn("thanks"),), calls=(Call("month_outlook"),), views=())
    assert expected_views(case) == [frozenset()]
    case = Case(
        "c",
        "x",
        (Turn("a", views=(ViewKind.BUDGETS,)), Turn("b", views=())),
        views=(ViewKind.MONTH_OUTLOOK,),  # the turn's own label wins over the case's
    )
    assert expected_views(case) == [frozenset({BUDGETS}), frozenset()]


def test_spoken_is_per_case_or_per_turn() -> None:
    case = Case("c", "x", (Turn("a"), Turn("b", spoken=True)))
    assert [is_spoken(case, n) for n in range(2)] == [False, True]
    assert is_spoken(Case("c", "x", (Turn("a"),), spoken=True), 0)


def test_the_views_cases() -> None:
    views = [c for c in CASES if c.area == "views"]
    assert 55 <= len(views) <= 70
    ids = [c.id for c in views]
    assert len(ids) == len(set(ids))
    live = {k.value for k, s in CATALOG.items() if s.status is ViewStatus.LIVE}
    for case in views:
        labels = expected_views(case)
        # Every turn of every views case is scored, and only on views a client can get.
        assert all(lab is not None for lab in labels), case.id
        assert all(lab <= live for lab in labels if lab is not None), case.id
    covered = {k for c in views for lab in expected_views(c) for k in lab or ()}
    assert covered == live
    spoken = [c for c in views if c.spoken]
    assert len(spoken) >= 10
    # Each spoken case is a copy of a typed one, with the same views.
    typed = {c.id: c for c in views if not c.spoken}
    for case in spoken:
        twin = typed[case.id.replace("views-spoken-", "views-")]
        assert expected_views(case) == expected_views(twin)
        assert case.turns == twin.turns
    # Affordability is planned, so it expects the outlook for now.
    afford = typed["views-afford-trip-march"]
    assert expected_views(afford) == [frozenset({OUTLOOK})]
    assert sum(1 for c in views if expected_views(c)[-1] == frozenset()) >= 10
    assert sum(1 for c in views if len(c.turns) > 1) >= 5


# --- metrics ------------------------------------------------------------------------------


def test_all_right() -> None:
    s = score([_tv({OUTLOOK}, {OUTLOOK}), _tv({BUDGETS, OUTLOOK}, {BUDGETS, OUTLOOK}), _tv(set())])
    assert (s.precision, s.recall, s.f1) == (1.0, 1.0, 1.0)
    assert (s.macro_precision, s.macro_recall, s.macro_f1) == (1.0, 1.0, 1.0)
    assert (s.exact, s.silence, s.over, s.under) == (1.0, 1.0, 0.0, 0.0)
    assert (s.scored, s.silent) == (3, 1)


def test_one_extra_view() -> None:
    s = score([_tv({OUTLOOK}, {OUTLOOK, LEDGER}), _tv({BUDGETS}, {BUDGETS})])
    assert s.precision == pytest.approx(2 / 3)
    assert s.recall == 1.0
    assert s.f1 == pytest.approx(0.8)
    assert (s.exact, s.over, s.under) == (0.5, 0.5, 0.0)
    # Per kind: outlook 1/1, budgets 1/1, ledger 0 (opened, never wanted).
    assert s.macro_precision == pytest.approx(2 / 3)
    assert s.macro_recall == pytest.approx(2 / 3)
    assert s.macro_f1 == pytest.approx(2 / 3)
    assert s.silence is None  # no turn should have opened nothing


def test_one_missing_view_and_a_turn_with_no_tool() -> None:
    s = score([_tv({TRIP, OUTLOOK}, {TRIP}), _tv({BUDGETS}, set())])
    assert s.precision == 1.0
    assert s.recall == pytest.approx(1 / 3)
    assert s.f1 == pytest.approx(0.5)
    assert (s.exact, s.over, s.under) == (0.0, 0.0, 1.0)
    assert s.macro_recall == pytest.approx(1 / 3)  # trip 1, outlook 0, budgets 0


def test_silence_kept_and_broken() -> None:
    s = score([_tv(set(), set()), _tv(set(), {OUTLOOK}), _tv(set(), set()), _tv(None, {LEDGER})])
    assert s.silence == pytest.approx(2 / 3)
    assert s.scored == 3  # the unlabelled turn is left out of every view figure
    assert s.precision == 0.0 and s.recall is None
    assert s.f1 == 0.0
    assert s.over == pytest.approx(1 / 3)


def test_nothing_to_count_is_none_not_zero() -> None:
    s = score([_tv(None)])
    assert s.precision is s.recall is s.f1 is s.exact is s.silence is None
    assert s.macro_f1 is s.present_refusals is s.brief is s.grounded is None
    assert not view_metrics.counted([_tv(None)])
    assert view_metrics.section([_tv(None)]) == []


def test_present_refusals_are_a_share_of_present_calls() -> None:
    s = score([_tv(None, present_calls=3, present_refused=1), _tv({OUTLOOK}, present_calls=1)])
    assert s.present_refusals == pytest.approx(1 / 4)
    assert s.present_calls == 4


def test_spoken_rates() -> None:
    turns = [
        _tv(None, spoken=True, brief=True, grounded=True),
        _tv(None, spoken=True, brief=False, grounded=True),
        _tv(None),
    ]
    s = score(turns)
    assert (s.brief, s.grounded, s.spoken) == (0.5, 1.0, 2)


def test_two_rounds_give_mean_min_and_max() -> None:
    turns = [
        _tv({OUTLOOK}, {OUTLOOK}, round_no=1),
        _tv(set(), set(), round_no=1),
        _tv({OUTLOOK}, set(), round_no=2),
        _tv(set(), {BUDGETS}, round_no=2),
    ]
    rounds = by_round(turns)
    assert [r.exact for r in rounds] == [1.0, 0.0]
    figures_ = spread(rounds)
    exact = figures_["exact"]
    assert exact is not None and (exact.mean, exact.low, exact.high) == (0.5, 0.0, 1.0)
    # Round 1 has no wrong view, so its precision is 1; round 2 opened one wrong one.
    precision = figures_["precision"]
    assert precision is not None and (precision.low, precision.high) == (0.0, 1.0)
    assert figures_["brief"] is None
    text = "\n".join(view_metrics.section(turns))
    assert "| Exact-set match | 50% (0%-100%) |" in text
    assert "| Spoken brevity | n/a |" in text


# --- number reading and grounding ---------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("S$1,412.50 left", [("1,412.50", D("1412.50"), D("0.01"))]),
        ("about 1,400", [("1,400", D(1400), D(100))]),
        ("roughly 1.4k", [("1.4k", D(1400), D(100))]),
        ("2k for the trip", [("2k", D(2000), D(1000))]),
        ("about fourteen hundred", [("fourteen hundred", D(1400), D(100))]),
        ("two thousand five hundred", [("two thousand five hundred", D(2500), D(100))]),
        ("three hundred and twenty", [("three hundred and twenty", D(320), D(10))]),
        ("twenty-five rides", [("twenty-five", D(25), D(1))]),
        ("a hundred and fifty", [("a hundred and fifty", D(150), D(10))]),
        ("2 thousand", [("2 thousand", D(2000), D(1000))]),
        ("48% used", [("48", D(48), D(1))]),
        ("you have 3 budgets", [("3", D(3), D(1))]),
    ],
)
def test_figures_in_digits_and_words(text: str, found: list[tuple[str, D, D]]) -> None:
    assert [(f.text, f.value, f.step) for f in figures(text)] == found


@pytest.mark.parametrize(
    "text",
    [
        "payday is on the 25th",
        "from 28 Sep to 3 Oct 2026",
        "on September 28, 2026",
        "in November 2026",
        "on 2026-11-25",
        "at 2pm or 14:00",
        "1-31 Oct",
        "the one at Kopitiam",
        "your A320 flight",
    ],
)
def test_dates_times_and_names_are_not_figures(text: str) -> None:
    assert figures(text) == []


@pytest.mark.parametrize(
    ("said", "actual", "ok"),
    [
        ("1,412.50", "1412.50", True),
        ("1,412.5", "1412.50", True),
        ("1,412", "1412.50", True),  # to the dollar
        ("1,400", "1412.50", True),  # to the hundred
        ("fourteen hundred", "1412.50", True),
        ("1.4k", "1412.50", True),
        ("1,500", "1412.50", False),  # 1,412.50 rounds to 1,400
        ("1,412.60", "1412.50", False),  # said to the cent, and wrong
        ("two thousand", "1950", True),
        ("two thousand", "1600", False),  # rounds to 2,000 at the thousand, but 25% off
        ("48", "47.96", True),
        ("3", "2.6", False),  # more than 10% off
        ("1,672.78", "-1672.78", True),  # the sign is the words' job
    ],
)
def test_rounding_as_people_say_it(said: str, actual: str, ok: bool) -> None:
    (figure,) = figures(said)
    assert said_as(figure, D(actual)) is ok


def test_said_as_takes_a_figure() -> None:
    assert said_as(Figure("1,400", D(1400), D(100)), D("1449.99"))
    assert not said_as(Figure("1,400", D(1400), D(100)), D("1450.01"))


def test_grounding_against_the_turns_evidence() -> None:
    evidence = ['{"spent": {"amount": "460.03"}, "left": {"amount": "1412.50"}}', "3 budgets"]
    assert ungrounded("About fourteen hundred left, 460 spent, 3 budgets.", evidence) == []
    assert ungrounded("You have 1,412.50 left and 900 spare.", evidence) == ["900"]
    # A date in the evidence is not a figure: its year doesn't back "2,000".
    assert ungrounded("It lands on 2,000 by then.", ["due 2026-11-25"]) == ["2,000"]
    check = SpokenGrounded()
    assert check.holds_for("Payday is on the 25th.", [])
    assert not check.holds_for("You spent 999.", ["spent 460.03"])
    assert check.missing("You spent 999.", ["spent 460.03"]) == ["999"]


# --- brevity ------------------------------------------------------------------------------


def test_sentences_and_words() -> None:
    assert sentences("You've S$1,412.50 left. That's fine!") == [
        "You've S$1,412.50 left",
        "That's fine",
    ]
    assert len(sentences("Groceries 88.45\nTransport 96.30\nDining 143.90")) == 3
    assert sentences("Is that right?") == ["Is that right"]
    assert words("Yes \N{EM DASH} S$1,412.50 left \N{SLIGHTLY SMILING FACE}") == [
        "Yes",
        "S$1,412.50",
        "left",
    ]


def test_spoken_brief_limits() -> None:
    brief = SpokenBrief()
    assert brief.holds_for("You've 1,412.50 left this month. You're on track.")
    assert not brief.holds_for("One. Two. Three.")
    assert brief.holds_for(" ".join(["word"] * 45) + ".")
    assert not brief.holds_for(" ".join(["word"] * 46) + ".")


# --- the runner's records and the reports -------------------------------------------------


def _spoken_result(round_no: int = 1) -> CaseResult:
    case = Case(
        "views-x", "views", (Turn("how's my month?"),), calls=(Call("month_outlook"),), spoken=True
    )
    turn = TurnLog(
        "how's my month?",
        replies=["You've about fourteen hundred left. Spent 460 so far."],
        calls=[("month_outlook", {}), ("present", {"view": "finance.spending"})],
        results=[
            ("month_outlook", "Left: 1,412.50"),
            ("present", "Error: finance.spending isn't open yet."),
        ],
        views=[{"view": OUTLOOK, "view_id": OUTLOOK, "summary": {"spent": {"amount": "460.03"}}}],
        spoken=True,
    )
    return CaseResult(case, [turn], [], round_no=round_no)


def test_a_turn_log_scores_its_views_present_and_speech() -> None:
    result = _spoken_result()
    (turn,) = result.turns
    assert turn.present_calls == 1 and turn.present_refused == 1
    assert turn.spoken_checks() == (True, [])  # 460 is in the view's summary
    (tv,) = result.view_turns()
    assert tv == TurnViews(frozenset({OUTLOOK}), frozenset({OUTLOOK}), 1, 1, True, True, True)
    assert TurnLog("hi").spoken_checks() is None


def test_the_report_and_the_files_carry_the_views(tmp_path: Path) -> None:
    summary = Summary("m", [_spoken_result(1), _spoken_result(2)], None)
    text = summary.markdown()
    assert "Views and speech (mean, min-max over 2 rounds)" in text
    assert "| `present` refusals (lower is better) | 100% (100%-100%) |" in text
    data = json.loads(_results_json(summary))
    assert data["views"]["spread"]["exact"]["mean"] == 1.0
    one = _as_json(_spoken_result())
    turn = one["turns"][0]  # type: ignore[index]
    assert turn["expected_views"] == [OUTLOOK]
    assert turn["spoken"] == {"brief": True, "grounded": True, "ungrounded": []}
    # compare reads them back the same way.
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    a.write_text(_results_json(summary))
    b.write_text(json.dumps([_as_json(_spoken_result())]))
    assert compare.load_views(a) == summary.view_turns()
    shown = compare.views_report(compare.load_views(a), compare.load_views(b), ("a", "b"))
    assert "Exact-set match" in shown and "100% (100%-100%)" in shown
    # A file from before views were recorded has none, and compare says nothing about them.
    old = tmp_path / "old.json"
    old.write_text(json.dumps([{"id": "x", "passed": True, "turns": [{"text": "hi"}]}]))
    assert compare.load_views(old) == []
    assert compare.views_report([], [], ("a", "b")) == ""


def test_dry_run_lists_the_views_cases_without_keys(capsys: pytest.CaptureFixture[str]) -> None:
    import asyncio

    assert asyncio.run(main(["--area", "views", "--dry-run"])) == 0
    out = capsys.readouterr().out
    count = sum(1 for c in CASES if c.area == "views")
    assert out.strip().endswith(f"{count} cases")
    assert "views-silence-thanks [views]: 'thanks!' -> none" in out
    assert _listing([Case("c", "x", (Turn("hi"),), unchanged=True)]).startswith(
        "c [x]: 'hi' -> unscored"
    )
