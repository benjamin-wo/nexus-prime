"""The Stage evals (ADR 0007, decision 7): the case set, the scorer on a fake brain and wire,
the figures and the targets, and ``--area stage --dry-run`` with no keys."""

from pathlib import Path

import pytest

from nexus.evals import __main__ as evals_main
from nexus.evals import stage_cases as cases
from nexus.evals import stage_metrics as metrics
from nexus.evals.stage_cases import EditCase, FastCase, PointCase
from nexus.evals.stage_rig import StageRig, StubModel, Turn
from nexus.evals.stage_run import run_case, run_rounds
from nexus.evals.stage_score import score_edit, score_point
from nexus.unreleased.stage.schemas import TargetMsg
from nexus.unreleased.stage.voice import FILLER_PHRASES, FillerCache, StreamingSpeaker

REFERENCE = [c for c in cases.EDIT if c.call is not None]


def run(**kw: object) -> metrics.CaseRun:
    base: dict[str, object] = {
        "id": "x",
        "kind": "point",
        "round_no": 1,
        "passed": True,
        "failures": (),
        "model_calls": 0,
        "seconds": 0.1,
        "highlight_s": 0.001,
        "first_audio_s": None,
        "filler_first": None,
        "audio": False,
        "targeted": (),
        "said": (),
    }
    return metrics.CaseRun(**{**base, **kw})  # type: ignore[arg-type]


# --- The case set -------------------------------------------------------------------------


def test_the_set_is_big_enough_and_its_ids_are_unique() -> None:
    assert len(cases.POINT) >= 40
    assert len(cases.EDIT) >= 30
    assert len(cases.FAST) >= 10
    ids = [c.id for c in cases.CASES]
    assert len(set(ids)) == len(ids)
    assert cases.AUDIO <= set(ids)
    assert 8 <= len(cases.AUDIO) <= 12


def test_some_pointing_cases_should_target_nothing_and_some_need_a_tap() -> None:
    assert sum(1 for c in cases.POINT if not c.refs) >= 5
    assert any(c.selected for c in cases.POINT)
    assert {c.screen for c in cases.POINT} == {"itinerary", "moodboard", "comparison"}


def test_edit_cases_cover_every_operation() -> None:
    said = " ".join(c.say for c in cases.EDIT)
    for word in ("move", "add", "remove", "fix", "to 4 pm", "and add"):
        assert word in said
    assert len({a.kind for c in cases.EDIT for a in c.adds}) >= 4


def test_no_eval_file_runs_past_800_lines() -> None:
    for path in Path(evals_main.__file__).parent.glob("stage_*.py"):
        assert len(path.read_text().splitlines()) < 800, path.name


# --- The scorer, on a fake brain and wire -------------------------------------------------


@pytest.mark.parametrize("case", REFERENCE, ids=lambda c: c.id)
async def test_each_edit_case_passes_with_its_reference_call(case: EditCase) -> None:
    """The expected itinerary is what the tools make of the reference call, so a model that
    makes that call is marked right (and the case is not asking for something impossible)."""
    result = await run_case(case, 1, StubModel(call=case.call))
    assert result.passed, result.failures
    assert result.error is None


def by_say(text: str) -> EditCase:
    return next(c for c in cases.EDIT if c.say == text)


async def test_an_edit_that_changes_nothing_fails_a_case_that_wants_a_change() -> None:
    case = by_say("put the Alfama walk before the monastery")  # not a sure edit: the model's
    result = await run_case(case, 1, StubModel(call=None))
    assert not result.passed
    assert "order" in result.failures[0]
    assert result.model_calls == 1


async def test_a_wrong_edit_is_named_in_the_failure() -> None:
    case = by_say("put the Alfama walk before the monastery")
    wrong = {"move": {"slot": "Belem", "before": "Lunch"}}
    result = await run_case(case, 1, StubModel(call=wrong))
    assert not result.passed
    assert "Belem" in result.failures[0]


async def test_added_stops_are_graded_on_time_kind_and_length() -> None:
    case = by_say("add a one hour rest at 4")
    add = {"title": "Rest", "start": "16:00", "duration_min": 60, "kind": "reset"}
    assert (await run_case(case, 1, StubModel(call={"add": add}))).passed
    short = await run_case(case, 1, StubModel(call={"add": {**add, "duration_min": 30}}))
    assert not short.passed
    assert "new stops" in short.failures[0]
    early = await run_case(case, 1, StubModel(call={"add": {**add, "start": "15:45"}}))
    assert not early.passed
    wrong_kind = await run_case(case, 1, StubModel(call={"add": {**add, "kind": "sight"}}))
    assert not wrong_kind.passed


async def test_a_move_to_a_time_is_graded_on_the_time_asked() -> None:
    case = by_say("move Belem Tower to 2 pm")
    late = {
        "remove": "Belem",
        "add": {"title": "Belem Tower", "start": "15:00", "duration_min": 60},
    }
    result = await run_case(case, 1, StubModel(call=late))
    assert not result.passed
    assert "14:00" in result.failures[0]


async def test_an_edit_that_touches_another_day_fails() -> None:
    case = by_say("delete the sunset stop")
    rig = StageRig(StubModel(call={"day": 2, "remove": "Moorish"}))
    await rig.stage("itinerary")
    turn = await rig.say(case.say)
    failures = score_edit(case, turn)
    assert any("day_2 changed" in f for f in failures)


def fake_turn(refs: list[str] | None) -> Turn:
    sent = [] if refs is None else [(0.001, TargetMsg(screen_id="s", anchors=refs))]
    return Turn("x", 0.1, 0, sent, None, None)  # type: ignore[arg-type]


def test_pointing_is_an_exact_match_of_the_first_highlight_in_order() -> None:
    case = PointCase("p", "#3 and #1", ("#3", "#1"))
    assert score_point(case, fake_turn(["#3", "#1"])) == []
    assert score_point(case, fake_turn(["#1", "#3"]))
    assert score_point(case, fake_turn(["#3"]))
    assert score_point(case, fake_turn(["#3", "#1", "#2"]))
    nothing = PointCase("p", "thanks", ())
    assert score_point(nothing, fake_turn(None)) == []
    assert score_point(nothing, fake_turn([])) == []  # a pill with no anchors lights nothing
    assert score_point(nothing, fake_turn(["#4"]))


async def test_pointing_and_fast_cases_run_on_the_stage_without_the_real_model() -> None:
    point = next(c for c in cases.POINT if c.say == "the first two")
    result = await run_case(point, 1, StubModel())
    assert result.passed
    assert result.targeted == ("#1", "#2")
    assert result.highlight_s is not None
    assert result.highlight_s < 0.2
    fast = next(c for c in cases.FAST if c.say == "show day 2")
    done = await run_case(fast, 1, StubModel())
    assert done.passed
    assert done.model_calls == 0


async def test_a_fast_case_fails_if_a_model_was_called() -> None:
    case = FastCase("f", "what's the weather like", cases.Expect())
    result = await run_case(case, 1, StubModel())
    assert not result.passed
    assert result.failures == ("1 model call(s)",)


async def test_the_fast_path_cases_pass_on_the_brain() -> None:
    for case in cases.FAST:
        result = await run_case(case, 1, StubModel())
        assert result.passed, (case.id, case.say, result.failures)


async def test_a_case_that_raises_is_a_failed_run_not_a_crash() -> None:
    bad = PointCase("p", "this one", ("#1",), selected="no such stop")
    result = await run_case(bad, 1, StubModel())
    assert not result.passed
    assert result.error is not None
    assert "no such stop" in result.error


async def test_rounds_run_every_case_each_time() -> None:
    few = cases.pick(["stage-point-0", "stage-edit-0", "stage-fast-0"])
    runs = await run_rounds(
        few, StubModel(), repeat=2, concurrency=3, speaker_factory=None, cached=frozenset()
    )
    assert len(runs) == 2 * len(few)
    assert {r.round_no for r in runs} == {1, 2}
    assert {r.id for r in runs} == {c.id for c in few}


# --- First audio, through a fake text-to-speech --------------------------------------------


class FakeTts:
    sample_rate = 24000

    async def synth(self, text: str) -> bytes:
        return b"\x01\x00" * 2400


async def test_first_audio_is_read_off_the_first_frame_and_split_by_filler() -> None:
    tts = FakeTts()
    fillers = FillerCache(tts)
    await fillers.warm()
    cached = frozenset(p for p in FILLER_PHRASES if fillers.get(p) is not None)
    assert cached

    def speaker(emit):  # type: ignore[no-untyped-def]
        return StreamingSpeaker(emit, tts, fillers)

    day = next(c for c in cases.FAST if c.say == "show day 2")
    plain = await run_case(day, 1, StubModel(), speaker, cached)
    assert plain.audio
    assert plain.first_audio_s is not None
    assert plain.filler_first is False
    save = next(c for c in cases.FAST if c.say == "save this as Lisbon May")
    filler = await run_case(save, 1, StubModel(), speaker, cached)
    assert filler.first_audio_s is not None
    assert filler.filler_first is True
    silent = await run_case(day, 1, StubModel())
    assert silent.first_audio_s is None


# --- The figures and the targets ----------------------------------------------------------


def test_accuracy_is_the_mean_over_rounds_with_the_worst_and_best() -> None:
    runs = [
        run(id="a", round_no=1),
        run(id="b", round_no=1, passed=False),
        run(id="a", round_no=2),
        run(id="b", round_no=2),
    ]
    found = metrics.accuracy(runs, "point")
    assert found is not None
    assert (found.mean, found.low, found.high, found.n) == (0.75, 0.5, 1.0, 2)
    assert metrics.accuracy(runs, "edit") is None


def test_coverage_counts_turns_with_no_model_call() -> None:
    runs = [run(model_calls=0), run(model_calls=2), run(kind="fast", model_calls=0)]
    both = metrics.coverage(runs)
    assert both is not None
    assert both.mean == pytest.approx(2 / 3)
    fast = metrics.coverage(runs, "fast")
    assert fast is not None
    assert fast.mean == 1.0


def test_latency_has_a_median_and_a_p90_and_skips_turns_with_no_sample() -> None:
    runs = [run(highlight_s=s) for s in (0.01, 0.02, 0.03, 0.04, 0.5)] + [run(highlight_s=None)]
    found = metrics.highlight(runs)
    assert found is not None
    assert found.median == 0.03
    assert found.p90 > 0.04
    assert found.n == 5
    assert metrics.highlight([run(highlight_s=None)]) is None


def test_first_audio_only_counts_real_speech_turns_and_splits_by_filler() -> None:
    runs = [
        run(audio=True, first_audio_s=0.001, filler_first=True),
        run(audio=True, first_audio_s=2.0, filler_first=False),
        run(audio=True, first_audio_s=3.0, filler_first=False),
        run(audio=False, first_audio_s=9.0),
    ]
    both = metrics.first_audio(runs)
    assert both is not None
    assert both.median == 2.0
    assert both.n == 3
    plain = metrics.first_audio(runs, filler=False)
    assert plain is not None
    assert plain.median == 2.5
    quick = metrics.first_audio(runs, filler=True)
    assert quick is not None
    assert quick.median == 0.001


def verdict(name: str, runs: list[metrics.CaseRun]) -> metrics.Verdict:
    return next(v for v in metrics.verdicts(runs) if v.name.startswith(name))


def test_targets_pass_and_miss_as_the_numbers_fall() -> None:
    good = [run(id=str(i), passed=i != 0) for i in range(20)]  # 19 of 20: exactly 95%
    assert verdict("Pointing", good).ok is True
    bad = [run(id=str(i), passed=i > 1) for i in range(20)]  # 18 of 20
    assert verdict("Pointing", bad).ok is False
    edits = [run(id=str(i), kind="edit", passed=i != 0) for i in range(10)]  # 90%
    assert verdict("Edit", edits).ok is True
    assert verdict("Edit", [run(kind="edit", passed=False)]).ok is False
    assert verdict("Highlight", [run(highlight_s=0.199)]).ok is True
    assert verdict("Highlight", [run(highlight_s=0.2)]).ok is False
    slow = [run(audio=True, first_audio_s=1.6, filler_first=False)]
    assert verdict("First-audio", slow).ok is False
    quick = [run(audio=True, first_audio_s=1.4, filler_first=False)]
    assert verdict("First-audio", quick).ok is True


def test_a_figure_with_nothing_behind_it_is_not_measured_and_dead_speech_is_a_miss() -> None:
    assert verdict("First-audio", [run()]).ok is None
    assert verdict("Edit", [run()]).ok is None
    silent = [run(audio=True, first_audio_s=None)]
    assert verdict("First-audio", silent).ok is False


def test_the_report_says_miss_for_a_missed_target_and_lists_what_failed() -> None:
    runs = [
        run(id="stage-point-01", passed=False, failures=("lit nothing, wanted ['#4']",)),
        run(
            id="stage-point-01", round_no=2, passed=False, failures=("lit nothing, wanted ['#4']",)
        ),
        run(id="stage-point-02"),
        run(id="stage-point-02", round_no=2),
    ]
    text = metrics.markdown(runs, "some/model", "tts", 2)
    assert "| MISS |" in text
    assert "stage-point-01 [point] 2/2 runs: lit nothing, wanted ['#4']" in text
    assert "stage-point-02 " not in text.split("Cases that failed")[1]
    assert "50.0%" in text
    assert metrics.failing([run()]) == []


def test_runs_are_written_so_that_compare_can_read_them() -> None:
    row = run(id="stage-point-07", passed=False).as_json()
    assert row["id"] == "stage-point-07"
    assert row["passed"] is False
    assert row["area"] == "stage"


# --- The command line ---------------------------------------------------------------------


async def test_dry_run_lists_the_stage_cases_with_no_keys(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in ("OPENROUTER_API_KEY", "EVAL_DATABASE_URL", "TEST_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    assert await evals_main.main(["--area", "stage", "--dry-run"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == f"{len(cases.CASES)} cases"
    assert len(out) == len(cases.CASES) + 1
    assert any("[stage/point]" in line for line in out)
    assert any("[stage/edit]" in line for line in out)
    assert any("[stage/fast]" in line for line in out)


async def test_dry_run_takes_a_case_prefix(capsys: pytest.CaptureFixture[str]) -> None:
    assert await evals_main.main(["--area", "stage", "--case", "stage-fast", "--dry-run"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[-1] == f"{len(cases.FAST)} cases"


async def test_the_stage_area_cannot_be_mixed_with_another() -> None:
    with pytest.raises(SystemExit):
        await evals_main.main(["--area", "stage", "--area", "views", "--dry-run"])
