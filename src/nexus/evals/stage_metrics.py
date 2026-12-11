"""The Stage figures (ADR 0007, decision 7), worked out from one record per case run.

Pure functions over ``CaseRun``, so the runner and the unit tests score the same way:

- pointing accuracy: of the pointing cases, the share whose first highlight lit exactly the
  wanted anchors;
- edit accuracy: of the edit cases, the share whose resulting itinerary matches;
- fast-path coverage: the share of turns answered with no model call (and, for the fast cases
  alone, the share that also did what was asked);
- highlight latency: seconds from the turn's start to its first ``stage.target``;
- first-audio latency: seconds from the turn's start to its first audio frame, on the turns run
  through the real text-to-speech, split by whether the first line was a cached filler.

With ``--repeat`` an accuracy is the mean over the rounds, shown with the worst and best round;
latencies pool every sample of every round. A target that is missed is reported as missed.
"""

import statistics
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass

POINTING_TARGET = 0.95
EDIT_TARGET = 0.90
HIGHLIGHT_MEDIAN_TARGET_S = 0.200
FIRST_AUDIO_MEDIAN_TARGET_S = 1.5
NO_TARGET = "no target"


@dataclass(frozen=True, slots=True)
class CaseRun:
    """One case in one round."""

    id: str
    kind: str  # point, edit or fast
    round_no: int
    passed: bool
    failures: tuple[str, ...]
    model_calls: int
    seconds: float
    highlight_s: float | None  # turn start to the first stage.target
    first_audio_s: float | None  # turn start to the first audio frame (real TTS turns only)
    filler_first: bool | None  # the first spoken line was a cached filler
    audio: bool  # the turn was run through the real text-to-speech
    targeted: tuple[str, ...]
    said: tuple[str, ...]
    error: str | None = None

    def as_json(self) -> dict[str, object]:
        return {"area": "stage", **asdict(self)}


@dataclass(frozen=True, slots=True)
class Spread:
    mean: float
    low: float
    high: float
    n: int  # cases a round


@dataclass(frozen=True, slots=True)
class Latency:
    median: float
    p90: float
    n: int


@dataclass(frozen=True, slots=True)
class Verdict:
    name: str
    got: str
    want: str
    ok: bool | None  # None: not measured


def spread(values: Sequence[float], n: int) -> Spread | None:
    if not values:
        return None
    return Spread(statistics.fmean(values), min(values), max(values), n)


def latency(samples: Sequence[float]) -> Latency | None:
    if not samples:
        return None
    median = statistics.median(samples)
    p90 = statistics.quantiles(samples, n=10)[-1] if len(samples) >= 2 else median
    return Latency(median, p90, len(samples))


def _rounds(runs: Sequence[CaseRun]) -> list[list[CaseRun]]:
    numbers = sorted({r.round_no for r in runs})
    return [[r for r in runs if r.round_no == n] for n in numbers]


def _per_round(runs: Sequence[CaseRun], share: Callable[[CaseRun], bool]) -> Spread | None:
    rates = [sum(share(r) for r in rnd) / len(rnd) for rnd in _rounds(runs) if rnd]
    return spread(rates, len(runs) // max(1, len(_rounds(runs))))


def accuracy(runs: Sequence[CaseRun], kind: str) -> Spread | None:
    return _per_round([r for r in runs if r.kind == kind], lambda r: r.passed)


def coverage(runs: Sequence[CaseRun], kind: str | None = None) -> Spread | None:
    """The share of turns answered with no model call (all kinds, or one)."""
    chosen = [r for r in runs if kind is None or r.kind == kind]
    return _per_round(chosen, lambda r: r.model_calls == 0)


def highlight(runs: Sequence[CaseRun]) -> Latency | None:
    return latency([r.highlight_s for r in runs if r.highlight_s is not None])


def first_audio(runs: Sequence[CaseRun], *, filler: bool | None = None) -> Latency | None:
    """First-audio latency of the real-TTS turns; ``filler`` picks only the turns whose first
    line was (True) or was not (False) a cached filler."""
    return latency(
        [
            r.first_audio_s
            for r in runs
            if r.audio
            and r.first_audio_s is not None
            and (filler is None or bool(r.filler_first) == filler)
        ]
    )


def failing(runs: Sequence[CaseRun]) -> list[tuple[str, str, int, int, str]]:
    """(id, kind, failed runs, runs, the commonest failure) of every case that failed at all,
    worst first."""
    out = []
    for case_id in sorted({r.id for r in runs}):
        mine = [r for r in runs if r.id == case_id]
        bad = [r for r in mine if not r.passed]
        if not bad:
            continue
        why = Counter((r.error or "; ".join(r.failures)) for r in bad).most_common(1)[0][0]
        out.append((case_id, mine[0].kind, len(bad), len(mine), why))
    return sorted(out, key=lambda f: (-f[2] / f[3], f[0]))


def _pct(s: Spread | None) -> str:
    if s is None:
        return "n/a"
    shown = f"{s.mean:.1%}"
    return shown if s.low == s.high else f"{shown} (rounds {s.low:.1%} to {s.high:.1%})"


def _ms(seconds: float) -> str:
    if seconds >= 1:
        return f"{seconds:.2f} s"
    return f"{seconds * 1000:.0f} ms" if seconds >= 0.01 else f"{seconds * 1000:.2f} ms"


def _lat(m: Latency | None) -> str:
    return "n/a" if m is None else f"median {_ms(m.median)}, p90 {_ms(m.p90)} (n={m.n})"


def verdicts(runs: Sequence[CaseRun]) -> list[Verdict]:
    """Every target against the figure, honestly: a miss is a miss."""
    out: list[Verdict] = []
    for name, kind, target in (
        ("Pointing accuracy", "point", POINTING_TARGET),
        ("Edit accuracy", "edit", EDIT_TARGET),
    ):
        found = accuracy(runs, kind)
        out.append(
            Verdict(
                name,
                _pct(found),
                f">= {target:.0%}",
                None if found is None else found.mean >= target,
            )
        )
    cover = coverage(runs)
    out.append(Verdict("Fast-path coverage", _pct(cover), NO_TARGET, None))
    light = highlight(runs)
    out.append(
        Verdict(
            "Highlight latency (median)",
            _lat(light),
            f"< {_ms(HIGHLIGHT_MEDIAN_TARGET_S)}",
            None if light is None else light.median < HIGHLIGHT_MEDIAN_TARGET_S,
        )
    )
    audio = first_audio(runs)
    tried = sum(r.audio for r in runs)
    if audio is None and tried:
        out.append(
            Verdict(
                "First-audio latency (median)",
                f"no audio frame in {tried} real-speech runs",
                f"< {_ms(FIRST_AUDIO_MEDIAN_TARGET_S)}",
                False,
            )
        )
        return out
    out.append(
        Verdict(
            "First-audio latency (median)",
            _lat(audio),
            f"< {_ms(FIRST_AUDIO_MEDIAN_TARGET_S)}",
            None if audio is None else audio.median < FIRST_AUDIO_MEDIAN_TARGET_S,
        )
    )
    return out


def _mark(v: Verdict) -> str:
    if v.ok is None:
        return "" if v.want == NO_TARGET else "not measured"
    return "PASS" if v.ok else "MISS"


def markdown(
    runs: Sequence[CaseRun], model: str, speech: str, repeat: int, notes: Sequence[str] = ()
) -> str:
    """The report: the figures against the targets, the sets, the cases that failed."""
    cases = len({r.id for r in runs})
    lines = [
        f"### Stage: {model}",
        "",
        f"- Speech: {speech}",
        f"- {cases} cases x {repeat} round{'s' if repeat != 1 else ''} = {len(runs)} runs",
        *(f"- {n}" for n in notes),
        "",
        "| Figure | Result | Target | |",
        "|---|---|---|---|",
        *(f"| {v.name} | {v.got} | {v.want} | {_mark(v)} |" for v in verdicts(runs)),
        "",
        "| Set | Cases | Passed | No model call | Highlight | Turn time |",
        "|---|---|---|---|---|---|",
    ]
    for kind, label in (("point", "Pointing"), ("edit", "Edits"), ("fast", "Fast paths")):
        mine = [r for r in runs if r.kind == kind]
        if not mine:
            continue
        seconds = latency([r.seconds for r in mine])
        lines.append(
            f"| {label} | {len({r.id for r in mine})} | {_pct(accuracy(runs, kind))} "
            f"| {_pct(coverage(runs, kind))} | {_lat(highlight(mine))} "
            f"| {_lat(seconds) if seconds else 'n/a'} |"
        )
    lines += ["", "First audio, real text-to-speech:", ""]
    for label, found in (
        ("all", first_audio(runs)),
        ("first line a cached filler", first_audio(runs, filler=True)),
        ("first line synthesised", first_audio(runs, filler=False)),
    ):
        lines.append(f"- {label}: {_lat(found)}")
    bad = failing(runs)
    lines += ["", f"Cases that failed ({len(bad)}):", ""]
    lines += [f"- {i} [{k}] {f}/{n} runs: {why}" for i, k, f, n, why in bad] or ["- none"]
    return "\n".join(lines)
