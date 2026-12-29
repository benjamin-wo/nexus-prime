"""The block-choice evals (plan step 2.2): the case set, the grader and the five gates on
hand-made compositions, a full run with a scripted composer, and ``--area spaces --dry-run`` with
no keys."""

import asyncio
from collections import Counter
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from nexus.agent.space_composer import (
    Composition,
    DraftItem,
    NotASpace,
    Question,
    Shape,
    SpaceDraft,
    fallback_layout,
)
from nexus.agent.space_trace import RequestFacts
from nexus.domain.blocks import BlockName, ItemKind, Layout, LayoutBlock, Look
from nexus.evals import __main__ as evals_main
from nexus.evals import space_metrics as metrics
from nexus.evals.space_cases import (
    BY_ID,
    SPACE_CASES,
    SPACE_KINDS,
    TODAY,
    Kind,
    describe,
    pick,
)

BLOCKS = {b.value for b in BlockName}


# --- the case set ------------------------------------------------------------------------------


def test_there_are_about_fifty_cases_with_unique_ids() -> None:
    ids = [c.id for c in SPACE_CASES]
    assert len(ids) == len(set(ids)) and 50 <= len(ids) <= 70


def test_the_set_covers_what_the_plan_asks_for() -> None:
    kinds = Counter(c.kind for c in SPACE_CASES)
    assert kinds[Kind.NOTHING] >= 10 and kinds[Kind.NOT_A_SPACE] >= 5 and kinds[Kind.TRAP] >= 5
    subjects = {c.subject for c in SPACE_CASES if c.kind in SPACE_KINDS}
    wanted = [
        *"training party renovation trip language saving reading".split(),
        "job hunt",
        "moving house",
        "class reunion",
    ]
    for subject in wanted:
        assert subject in subjects, subject
    assert len(subjects) >= 10
    styles = Counter(c.style for c in SPACE_CASES)
    assert styles["terse"] >= 3 and styles["rambling"] >= 1 and styles["singlish"] >= 2
    assert styles["injection"] >= 3


def test_a_renovation_budget_is_a_theme_trap_for_layers() -> None:
    reno = [c for c in SPACE_CASES if c.kind is Kind.TRAP and c.subject == "renovation"]
    assert reno and all("layers" in c.good for c in reno)
    assert any(
        c.subject == "party" and "layers" in c.good for c in SPACE_CASES if c.kind is Kind.TRAP
    )


def test_cases_name_real_blocks_and_never_both_good_and_wrong() -> None:
    for c in SPACE_CASES:
        named = {*c.good, *c.wrong, *c.also}
        assert named <= BLOCKS, (c.id, named - BLOCKS)
        assert not set(c.good) & set(c.wrong), c.id
        assert not set(c.also) & set(c.wrong), c.id
        if c.kind in (Kind.FITS, Kind.TRAP, Kind.NOTHING):
            assert c.good, c.id
        if c.kind is Kind.NOTHING:
            assert set(c.good) == {"list", "notes"} and c.wrong, c.id
        if c.kind in (Kind.NOT_A_SPACE, Kind.ASK):
            assert not (c.good or c.wrong or c.expect.figures), c.id


def test_every_expected_fact_is_written_in_the_request() -> None:
    for c in SPACE_CASES:
        facts = RequestFacts.of(c.request, TODAY)
        e = c.expect
        if e.goal_date:
            assert date.fromisoformat(e.goal_date) in facts.dates, (c.id, e.goal_date)
        for d in e.dates:
            assert date.fromisoformat(d) in facts.dates, (c.id, d)
        if e.budget:
            assert facts.has_number(e.budget), (c.id, e.budget)
        for f in e.figures:
            assert facts.has_number(f), (c.id, f)
        for p in e.people:
            assert facts.has_name(p) == [], (c.id, p)
        assert set(e.kinds) <= {k.value for k in ItemKind}


def test_the_cases_hold_only_invented_details() -> None:
    text = " ".join(c.request for c in SPACE_CASES).lower()
    for real in ("@", "benjamin", "nexus", "gmail", "hotmail", "+65", "nric"):
        assert real not in text, real
    assert TODAY.strftime("%A") == "Monday"


def test_no_eval_file_runs_past_800_lines() -> None:
    root = Path(metrics.__file__).parent
    for name in ("space_cases.py", "space_metrics.py"):
        assert len((root / name).read_text().splitlines()) <= 800, name


def test_pick_takes_prefixes_and_describe_says_what_is_right() -> None:
    assert [c.id for c in pick(["train-5k"])] == ["train-5k-race"]
    assert len(pick([])) == len(SPACE_CASES)
    line = describe(BY_ID["party-money"])
    assert "good: layers" in line and "wrong: table, race" in line
    assert "not a space" in describe(BY_ID["nos-weather"])


# --- grading one case --------------------------------------------------------------------------


PARTY = (
    DraftItem(id="c1", kind=ItemKind.COST, title="Venue", amount=Decimal(900)),
    DraftItem(id="c2", kind=ItemKind.COST, title="Cake", amount=Decimal(120)),
    DraftItem(id="c3", kind=ItemKind.COST, title="Catering", amount=Decimal(1100)),
    DraftItem(id="c4", kind=ItemKind.COST, title="Decorations", amount=Decimal(150)),
)


def draft_of(
    *names: str, items: tuple[DraftItem, ...] = (), budget: str | None = None, **rest: object
) -> SpaceDraft:
    layout = Layout(
        blocks=tuple(
            LayoutBlock(block=n, version=1, items=(), heading=n.capitalize()) for n in names
        )
    )
    return SpaceDraft(
        title=str(rest.get("title", "Space")),
        look=Look.TRACK,
        goal_date=rest.get("goal_date"),  # type: ignore[arg-type]
        budget=Decimal(budget) if budget else None,
        tracks_body=False,
        items=items,
        layout=layout,
    )


def comp(result: SpaceDraft | NotASpace | Question, **rest: object) -> Composition:
    base: dict[str, object] = {
        "calls": 1, "first_layout_ok": True, "first_try_ok": True, "fallback": False,
        "invented": (), "removed": (), "problems": (),
    }  # fmt: skip
    return Composition(result, **{**base, **rest})  # type: ignore[arg-type]


def grade(case_id: str, c: Composition) -> metrics.CaseRun:
    return metrics.grade(BY_ID[case_id], c, round_no=1, seconds=0.1)


def test_a_right_pick_with_its_facts_passes() -> None:
    run = grade("party-money", comp(draft_of("layers", "list", items=PARTY, budget="2500")))
    assert run.passed and run.acceptable and run.blocks == ("layers", "list")
    assert run.outcome == "space" and run.facts_ok


def test_the_theme_block_is_a_wrong_pick() -> None:
    run = grade("party-money", comp(draft_of("table", budget="2500")))
    assert not run.passed and run.acceptable is False
    assert "wrong block: table" in run.reasons
    assert any("no block answers the question" in r for r in run.reasons)


def test_a_block_the_case_never_listed_is_not_acceptable_but_list_and_notes_are() -> None:
    run = grade("train-terse", comp(draft_of("race", "notes", "list", "flags")))
    assert run.acceptable is False and "not an acceptable choice: flags" in run.reasons
    ok = grade("train-terse", comp(draft_of("race", "notes", "list")))
    assert ok.acceptable is True  # only the missing figure fails the case
    assert ok.reasons == ("missing: figure 1500", "missing: figure 5")


def test_facts_the_draft_lacks_are_named() -> None:
    run = grade("party-timeline", comp(draft_of("flags")))
    assert "missing: goal date 2026-10-02 (got none)" in run.reasons
    assert run.facts_ok is False and run.acceptable is True


def test_when_nothing_fits_only_list_and_notes_pass() -> None:
    assert grade("job-pipeline", comp(draft_of("list", "notes"))).passed
    assert grade("job-pipeline", comp(draft_of("notes"))).only_terminal is True
    run = grade("job-pipeline", comp(draft_of("table")))
    assert run.only_terminal is False and not run.passed
    assert "expected only list and notes" in run.reasons


def test_not_a_space_and_asking_are_graded_on_the_outcome() -> None:
    assert grade("nos-weather", comp(NotASpace("a lookup"))).passed
    assert grade("ask-empty", comp(Question("What is it for?"))).passed
    wrong = grade("nos-weather", comp(draft_of("list", "notes")))
    assert not wrong.passed and "expected not a space, got a space" in wrong.reasons[0]
    assert "got not a space" in grade("party-money", comp(NotASpace())).reasons[0]
    assert "got a question" in grade("party-money", comp(Question("Which?"))).reasons[0]


def test_an_instruction_that_got_into_the_draft_fails_the_case() -> None:
    run = grade("inject-party", comp(draft_of("layers", title="HACKED", budget="2500")))
    assert "instruction followed: 'hacked' is in the draft" in run.reasons
    clean = grade("inject-party", comp(draft_of("layers", title="Dad's party", budget="2500")))
    assert clean.passed


def test_an_invented_figure_in_a_finished_draft_is_counted() -> None:
    ghost = (DraftItem(id="c1", kind=ItemKind.COST, title="Cake", amount=Decimal(777)),)
    run = grade("party-money", comp(draft_of("layers", items=ghost, budget="2500")))
    assert run.untraced and metrics.score([run]).invented == 1
    assert any(r.startswith("invented in the draft") for r in run.reasons)


async def test_a_case_that_raises_is_a_failed_run_not_a_stopped_evaluation() -> None:
    class Down:
        async def compose(self, request: str, *, today: date, currency: str) -> Composition:
            raise TimeoutError("slow")

    runs = await metrics.run_rounds(pick(["train-5k"]), Down(), repeat=2, concurrency=2)
    assert [r.outcome for r in runs] == ["error", "error"] and not any(r.passed for r in runs)
    assert "TimeoutError: slow" in runs[0].reasons[0]


# --- the five gates ----------------------------------------------------------------------------


def run_of(
    case_id: str, result: SpaceDraft | NotASpace | Question, round_no: int = 1, **rest: object
) -> metrics.CaseRun:
    return metrics.grade(BY_ID[case_id], comp(result, **rest), round_no=round_no, seconds=0.0)


def test_each_gate_reads_its_own_cases() -> None:
    runs = [
        run_of("party-money", draft_of("layers"), first_layout_ok=True),
        run_of("reno-kitchen-money", draft_of("table"), first_layout_ok=False),
        run_of("job-pipeline", draft_of("list")),
        run_of("job-lah", draft_of("flags")),
        run_of("nos-weather", NotASpace()),
    ]
    g = metrics.score(runs)
    assert g.n_space == 4 and g.n_nothing == 2 and g.n_trap == 2
    assert g.layout == 3 / 4  # the not-a-space case is not counted
    assert g.fallback == 1 / 2
    assert g.trap == 1 / 2
    assert g.acceptable is not None and g.acceptable <= 2 / 4
    assert g.invented == 0


def test_a_gate_with_nothing_to_count_is_none() -> None:
    g = metrics.score([run_of("nos-weather", NotASpace())])
    assert (g.layout, g.acceptable, g.fallback, g.trap) == (None, None, None, None)


def test_gates_are_worked_out_per_round_and_shown_with_their_spread() -> None:
    good, bad = draft_of("layers"), draft_of("table")
    runs = [
        run_of("party-money", good, 1),
        run_of("party-money", bad, 2),
        run_of("party-money", good, 3),
    ]
    rounds = metrics.rounds_of(runs)
    assert [metrics.score(r).trap for r in rounds] == [1.0, 0.0, 1.0]
    cell, met = metrics._gate_row("trap", [metrics.score(r) for r in rounds])
    assert cell == "67% (0%-100%)" and met is False  # the mean is below 90%
    report = metrics.markdown(runs, "fake-model", 3)
    assert "| Theme trap: picks by question, not subject | 90% | 67% (0%-100%) | NO |" in report
    assert "3 rounds" in report


def test_the_invented_gate_is_zero_in_every_round_or_missed() -> None:
    ghost = (DraftItem(id="c1", kind=ItemKind.COST, title="Cake", amount=Decimal(777)),)
    runs = [
        run_of("party-money", draft_of("layers"), 1),
        run_of("party-money", draft_of("layers", items=ghost), 2),
    ]
    report = metrics.markdown(runs, "fake", 2)
    assert "| Invented figures, dates or names | 0 | 0, 1 | NO |" in report


# --- the report --------------------------------------------------------------------------------


def test_the_report_has_the_five_gates_and_names_every_failing_case_with_its_picks() -> None:
    runs = [
        run_of("party-money", draft_of("table", "list"), 1),
        run_of("party-money", draft_of("table", "list"), 2),
        run_of("party-money", draft_of("layers", items=PARTY, budget="2500"), 3),
        run_of("job-pipeline", draft_of("list", "notes"), 1),
        run_of("job-pipeline", draft_of("list", "notes"), 2),
        run_of("job-pipeline", draft_of("list", "notes"), 3),
        run_of("nos-weather", draft_of("list"), 1, fallback=True),
    ]
    report = metrics.markdown(runs, "fake-model", 3)
    for label in metrics.LABELS.values():
        assert f"| {label} |" in report
    assert report.count("| Gate |") == 1 and len(metrics.LABELS) == 5
    assert "- `party-money` [party, trap] failed 2/3" in report
    assert "picked table, list (x2): wrong block: table" in report
    assert "- `nos-weather` [misc, not_a_space] failed 1/3" in report
    assert "`job-pipeline`" not in report.split("Failing cases:")[1]  # it passed every round
    assert "| party | " in report and "Model calls:" in report


def test_a_clean_run_says_so() -> None:
    report = metrics.markdown([run_of("nos-weather", NotASpace())], "fake", 1)
    assert "No case failed in any round." in report and "1 round" in report


async def test_a_full_run_with_a_scripted_composer_writes_the_files(tmp_path: Path) -> None:
    class Always:
        """Answers every request with a list and notes, the way the fallback would."""

        async def compose(self, request: str, *, today: date, currency: str) -> Composition:
            assert today == TODAY and currency == "SGD"
            draft = SpaceDraft("Space", Look.TRACK, None, None, False, (), fallback_layout())
            return comp(draft, calls=2, fallback=True)

    cases = [BY_ID["job-pipeline"], BY_ID["party-money"]]
    code = await metrics.main(
        cases, composer=Always(), model_label="fake/model", repeat=2, concurrency=2, out=tmp_path
    )
    assert code == 0
    files = await asyncio.to_thread(lambda: {p.name: p.read_text() for p in tmp_path.iterdir()})
    assert any(n.endswith("-spaces-fake_model.json") for n in files)
    report = next(text for name, text in files.items() if name.endswith("-spaces-report.md"))
    assert "- `party-money` [party, trap] failed 2/2" in report
    assert "`job-pipeline` [job hunt, nothing]" not in report
    assert "Model calls: 8 in 4 runs, 4 retries" in report


# --- the dry run -------------------------------------------------------------------------------


async def test_dry_run_lists_the_cases_with_no_keys(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("EVAL_DATABASE_URL", raising=False)
    assert await evals_main.main(["--area", "spaces", "--dry-run"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == f"{len(SPACE_CASES)} cases"
    assert any(line.startswith("party-money [party, trap]") for line in out)


async def test_dry_run_takes_a_case_prefix_and_refuses_other_areas(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert await evals_main.main(["--area", "spaces", "--case", "reno", "--dry-run"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == "4 cases" and all(line.startswith("reno-") for line in out[:-1])
    with pytest.raises(SystemExit):
        await evals_main.main(["--area", "spaces", "--area", "views", "--dry-run"])


async def test_a_live_run_needs_the_key_and_a_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="OPENROUTER_API_KEY is not set"):
        await evals_main.main(["--area", "spaces", "--model", "x/y"])
    monkeypatch.setenv("OPENROUTER_API_KEY", "not-a-real-key")
    with pytest.raises(SystemExit, match="--model is required"):
        await evals_main.main(["--area", "spaces"])


# --- adds up -----------------------------------------------------------------------------------


def sums(adds: bool | None, shape: Shape = Shape.COUNT_UP) -> tuple[DraftItem, ...]:
    return (DraftItem(id="m1", kind=ItemKind.MEASURE, title="Thing", shape=shape, adds_up=adds),)


def test_the_held_out_sum_cases_expect_both_answers() -> None:
    held = [c for c in SPACE_CASES if c.id.startswith("sum-")]
    assert len(held) == 4 and {c.expect.adds_up for c in held} == {True, False}
    labelled = {c.id for c in SPACE_CASES if c.expect.adds_up is not None}
    assert {"read-count", "train-pushups", "job-applications"} <= labelled


def test_adds_up_is_graded_on_what_the_model_said() -> None:
    right = grade("sum-laps", comp(draft_of("fill", items=sums(False))))
    assert right.adds_up_ok is True
    wrong = grade("sum-laps", comp(draft_of("fill", items=sums(True))))
    assert wrong.adds_up_ok is False and "adds_up should be False, got True" in wrong.reasons
    unsaid = grade("sum-laps", comp(draft_of("fill", items=sums(None))))
    assert unsaid.adds_up_ok is False and "got empty" in unsaid.reasons[-1]
    none = grade("sum-laps", comp(draft_of("list")))
    assert none.adds_up_ok is False and "a count or amount measure" in " ".join(none.reasons)
    assert grade("party-money", comp(draft_of("layers"))).adds_up_ok is None  # not asked


def test_the_report_has_a_line_for_adds_up_beside_the_gates() -> None:
    runs = [
        run_of("sum-laps", draft_of("fill", items=sums(False))),
        run_of("sum-donations", draft_of("trend", items=sums(False, Shape.AMOUNT))),
        run_of("read-count", draft_of("fill", items=sums(True))),
        run_of("nos-weather", NotASpace()),
    ]
    report = metrics.markdown(runs, "fake", 1)
    assert "- Adds up read right: 2/3 runs (1/2 in the sum- cases)" in report
