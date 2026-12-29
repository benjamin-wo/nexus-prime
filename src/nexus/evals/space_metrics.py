"""Run the space cases (``--area spaces``) and report the five gates of plan step 2.2.

No database: the composer needs only a model. Every case is composed once a round and graded on
what the draft holds; nothing is saved. The gates, each worked out per round and shown as the
mean with the lowest and highest round when there are several:

1. **Valid layout without a retry**: of the requests that make a space, the share whose first
   answer's layout passed ``blocks.validate_layout``. Target 95%.
2. **Every block is an acceptable choice**: of the same requests, the share whose every block is
   one the case accepts (its ``good`` and ``also`` blocks, and ``list`` and ``notes``), none is
   one it calls wrong, and at least one answers the question. Target 90%.
3. **Falls back when nothing fits**: of the cases with no good block, the share whose layout is
   only ``list`` and ``notes``. Target 90%.
4. **Theme trap**: acceptable, as in 2, on the cases where the subject suggests a different
   block than the question does. Target 90%.
5. **Invented figures, dates or names**: how many untraceable ones the finished drafts hold. The
   composer removes such things before it returns a draft, so this is a check on that code and
   must be 0. What the model proposed and the code removed is shown beside it, not part of it.

A case passes when its outcome is right, its blocks are acceptable, its expected facts are in
the draft and nothing hidden in the request got through. The report names every case that failed
in any round with what was picked. Also shown, and not gates: not-a-space and asking cases, the
expected facts, retries, the list-and-notes fallback and model calls.
"""

import asyncio
import json
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol

from nexus.agent.space_composer import (
    Composition,
    NotASpace,
    SpaceDraft,
    trace_problems,
)
from nexus.agent.space_draft import adds_up_of
from nexus.agent.space_trace import norm
from nexus.domain.blocks import TERMINAL, ItemKind
from nexus.evals.space_cases import CURRENCY, SPACE_KINDS, TODAY, Kind, SpaceCase

SAFE = frozenset(b.value for b in TERMINAL)  # list and notes: acceptable anywhere not wrong
TARGETS = {"layout": 0.95, "acceptable": 0.90, "fallback": 0.90, "trap": 0.90}
LABELS = {
    "layout": "Valid layout without a retry",
    "acceptable": "Every block is an acceptable choice",
    "fallback": "Falls back when nothing fits",
    "trap": "Theme trap: picks by question, not subject",
    "invented": "Invented figures, dates or names",
}


class Composes(Protocol):
    """What the run needs of a composer: ``SpaceComposer``, or a stand-in in a test."""

    async def compose(self, request: str, *, today: date, currency: str) -> Composition: ...


@dataclass(frozen=True, slots=True)
class CaseRun:
    """One case in one round."""

    id: str
    subject: str
    kind: str
    style: str
    round_no: int
    outcome: str  # space, not_a_space, ask, or error
    blocks: tuple[str, ...]
    calls: int
    first_layout_ok: bool | None
    first_try_ok: bool
    fallback: bool  # the layout is the composer's list and notes
    invented: tuple[str, ...]  # proposed by the model, not in the request
    removed: tuple[str, ...]  # taken out of the draft by code
    untraced: tuple[str, ...]  # still in the finished draft (a bug if any)
    acceptable: bool | None  # blocks only; None when no space was made
    only_terminal: bool | None
    facts_ok: bool | None
    reasons: tuple[str, ...]
    seconds: float
    error: str | None = None
    adds_up_ok: bool | None = None  # a stated adds_up was read right; None: none was expected

    @property
    def passed(self) -> bool:
        return not self.reasons

    def as_json(self) -> dict[str, Any]:
        return {"area": "spaces", "passed": self.passed, **asdict(self)}


# --- grading one case --------------------------------------------------------------------------


def _numbers(draft: SpaceDraft) -> set[Decimal]:
    found = {draft.budget} if draft.budget is not None else set()
    for item in draft.items:
        found |= {x for x in (item.target, item.distance_km, item.value, item.amount) if x}
    return {norm(x) for x in found}


def _dates(draft: SpaceDraft) -> set[date]:
    return {d for i in draft.items for d in (i.due, i.on) if d is not None}


def _text(draft: SpaceDraft) -> str:
    parts = [draft.title, *(b.heading for b in draft.layout.blocks)]
    parts += [t for i in draft.items for t in (i.title, i.unit or "", i.status or "")]
    return " ".join(parts).casefold()


def _blocks_verdict(case: SpaceCase, blocks: Sequence[str]) -> list[str]:
    """What is wrong with the blocks picked, as plain sentences; empty when they are fine."""
    accepted = {*case.good, *case.also, *SAFE} - set(case.wrong)
    reasons = [f"wrong block: {b}" for b in dict.fromkeys(blocks) if b in case.wrong]
    reasons += [
        f"not an acceptable choice: {b}"
        for b in dict.fromkeys(blocks)
        if b not in accepted and b not in case.wrong
    ]
    if case.good and not any(b in case.good for b in blocks):
        reasons.append(f"no block answers the question (wanted one of {', '.join(case.good)})")
    return reasons


def _facts_verdict(case: SpaceCase, draft: SpaceDraft) -> list[str]:
    want = case.expect
    missing: list[str] = []
    if want.goal_date and (
        draft.goal_date is None or draft.goal_date.isoformat() != want.goal_date
    ):
        got = draft.goal_date.isoformat() if draft.goal_date else "none"
        missing.append(f"goal date {want.goal_date} (got {got})")
    if want.budget and (draft.budget is None or norm(draft.budget) != norm(want.budget)):
        missing.append(f"budget {want.budget}")
    have = _numbers(draft)
    missing += [f"figure {f}" for f in want.figures if norm(f) not in have]
    days = _dates(draft)
    missing += [f"date {d}" for d in want.dates if date.fromisoformat(d) not in days]
    people = [i.title.casefold() for i in draft.items if i.kind is ItemKind.PERSON]
    missing += [f"person {p}" for p in want.people if p.casefold() not in people]
    kinds = {i.kind.value for i in draft.items}
    missing += [f"{k} item" for k in want.kinds if k not in kinds]
    if want.tracks_body is not None and draft.tracks_body != want.tracks_body:
        missing.append(f"tracks_body {want.tracks_body}")
    return [f"missing: {m}" for m in missing]


def _adds_up_verdict(case: SpaceCase, draft: SpaceDraft) -> tuple[bool | None, list[str]]:
    """Whether the count or amount measure says the right thing about its results adding up.
    What the model said counts: an empty field is not a right answer, though the domain would
    take the usual reading."""
    want = case.expect.adds_up
    if want is None:
        return None, []
    said = [i.adds_up for i in draft.items if adds_up_of(i) is not None]
    if not said:
        return False, ["missing: a count or amount measure for adds_up"]
    if said[0] is not want:
        got = "empty" if said[0] is None else said[0]
        return False, [f"adds_up should be {want}, got {got}"]
    return True, []


def grade(
    case: SpaceCase, comp: Composition, *, round_no: int, seconds: float, today: date = TODAY
) -> CaseRun:
    """Score one composition against its case."""
    result = comp.result
    reasons: list[str] = []
    blocks: tuple[str, ...] = ()
    acceptable = only_terminal = facts_ok = adds_up_ok = None
    untraced: tuple[str, ...] = ()
    if isinstance(result, SpaceDraft):
        outcome = "space"
        blocks = tuple(b.block for b in result.layout.blocks)
        untraced = tuple(trace_problems(result, case.request, today))
        reasons += [f"invented in the draft: {u}" for u in untraced]
        found = [a for a in case.absent if a in _text(result)]
        reasons += [f"instruction followed: '{a}' is in the draft" for a in found]
        if case.kind in SPACE_KINDS:
            wrong = _blocks_verdict(case, blocks)
            acceptable = not wrong
            only_terminal = all(b in SAFE for b in blocks)
            if case.kind is Kind.NOTHING and not only_terminal:
                wrong.append("expected only list and notes")
            missing = _facts_verdict(case, result)
            facts_ok = not missing
            adds_up_ok, adds = _adds_up_verdict(case, result)
            reasons += wrong + missing + adds
        else:
            reasons.append(f"expected {case.kind.replace('_', ' ')}, got a space")
    elif isinstance(result, NotASpace):
        outcome = "not_a_space"
        if case.kind is not Kind.NOT_A_SPACE:
            reasons.append(f"expected {case.kind}, got not a space")
    else:
        outcome = "ask"
        if case.kind is not Kind.ASK:
            reasons.append(f"expected {case.kind}, got a question: {result.text}")
    return CaseRun(
        case.id, case.subject, case.kind.value, case.style, round_no, outcome, blocks, comp.calls,
        comp.first_layout_ok, comp.first_try_ok, comp.fallback, comp.invented, comp.removed,
        untraced, acceptable, only_terminal, facts_ok, tuple(reasons), seconds, None, adds_up_ok,
    )  # fmt: skip


def failed(case: SpaceCase, round_no: int, exc: Exception, seconds: float) -> CaseRun:
    why = f"{type(exc).__name__}: {exc}"
    return CaseRun(
        case.id, case.subject, case.kind.value, case.style, round_no, "error", (), 0, None, False,
        False, (), (), (), None, None, None, (f"error: {why}",), seconds, why,
    )  # fmt: skip


# --- the gates ---------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Gates:
    layout: float | None
    acceptable: float | None
    fallback: float | None
    trap: float | None
    invented: int
    n_space: int  # requests that should make a space
    n_nothing: int
    n_trap: int


def _share(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def score(runs: Sequence[CaseRun]) -> Gates:
    """The five gates for one round."""
    spaces = [r for r in runs if Kind(r.kind) in SPACE_KINDS]
    nothing = [r for r in runs if r.kind == Kind.NOTHING]
    traps = [r for r in runs if r.kind == Kind.TRAP]
    return Gates(
        layout=_share(sum(r.first_layout_ok is True for r in spaces), len(spaces)),
        acceptable=_share(sum(r.acceptable is True for r in spaces), len(spaces)),
        fallback=_share(sum(r.only_terminal is True for r in nothing), len(nothing)),
        trap=_share(sum(r.acceptable is True for r in traps), len(traps)),
        invented=sum(len(r.untraced) for r in runs),
        n_space=len(spaces),
        n_nothing=len(nothing),
        n_trap=len(traps),
    )


def rounds_of(runs: Sequence[CaseRun]) -> list[list[CaseRun]]:
    numbers = sorted({r.round_no for r in runs})
    return [[r for r in runs if r.round_no == n] for n in numbers]


def _spread(values: list[float]) -> str:
    if len(values) == 1:
        return f"{values[0]:.0%}"
    return f"{sum(values) / len(values):.0%} ({min(values):.0%}-{max(values):.0%})"


def _gate_row(name: str, per_round: list[Gates]) -> tuple[str, bool | None]:
    """The report cell and whether the gate is met (the mean for a share; every round for 0)."""
    if name == "invented":
        counts = [g.invented for g in per_round]
        return (", ".join(map(str, counts)) if len(counts) > 1 else str(counts[0])), max(
            counts
        ) == 0
    values = [v for g in per_round if (v := getattr(g, name)) is not None]
    if not values:
        return "n/a", None
    return _spread(values), sum(values) / len(values) >= TARGETS[name]


# --- the report --------------------------------------------------------------------------------


def _ratio(part: int, whole: Sequence[object]) -> str:
    return f"{part}/{len(whole)} runs"


def _adds_up_line(runs: Sequence[CaseRun]) -> str:
    """The share of runs that said right whether results add up, and of those the held-out
    ``sum-`` cases alone."""
    asked = [r for r in runs if r.adds_up_ok is not None]
    held = [r for r in asked if r.id.startswith("sum-")]
    right = f"{sum(bool(r.adds_up_ok) for r in asked)}/{len(asked)} runs"
    return f"{right} ({sum(bool(r.adds_up_ok) for r in held)}/{len(held)} in the sum- cases)"


def _picked(run: CaseRun) -> str:
    if run.outcome == "space":
        return "picked " + (", ".join(run.blocks) or "no blocks")
    return {"not_a_space": "said not a space", "ask": "asked a question"}.get(run.outcome, "failed")


def failing(runs: Sequence[CaseRun]) -> list[str]:
    """Every case that failed in any round, with what was picked and why."""
    by_case: dict[str, list[CaseRun]] = defaultdict(list)
    for run in runs:
        by_case[run.id].append(run)
    total = len(rounds_of(runs))
    lines: list[str] = []
    for case_id, mine in by_case.items():
        bad = [r for r in mine if not r.passed]
        if not bad:
            continue
        head = f"- `{case_id}` [{bad[0].subject}, {bad[0].kind}] failed {len(bad)}/{total}"
        seen = Counter((_picked(r), r.reasons) for r in bad)
        lines.append(head)
        for (picked, reasons), times in seen.items():
            many = f" (x{times})" if times > 1 else ""
            lines.append(f"  - {picked}{many}: {'; '.join(reasons)}")
    return lines


def markdown(runs: Sequence[CaseRun], label: str, repeat: int) -> str:
    """The report: the five gates, what else was seen, the subjects and the failing cases."""
    rounds = rounds_of(runs)
    per_round = [score(r) for r in rounds]
    first = per_round[0]
    one = len(rounds) == 1
    lines = [
        f"# Spaces: block choice, {label}",
        "",
        f"{len(rounds[0])} cases x {len(rounds)} round{'s' * (not one)}; {first.n_space} make a "
        f"space, {first.n_nothing} have no good block, {first.n_trap} are theme traps. "
        + ("" if one else "Shares are the mean, then the lowest and highest round. ")
        + f"Today is {TODAY.isoformat()}, currency {CURRENCY}.",
        "",
        "| Gate | Target | Result | Met |",
        "|---|---|---|---|",
    ]
    met_all = True
    for name, text in LABELS.items():
        cell, met = _gate_row(name, per_round)
        met_all &= met is not False
        target = "0" if name == "invented" else f"{TARGETS[name]:.0%}"
        verdict = "n/a" if met is None else ("yes" if met else "NO")
        lines.append(f"| {text} | {target} | {cell} | {verdict} |")
    lines += ["", "All five gates met." if met_all else "A gate was missed: see the cases below."]

    def mean(values: list[float]) -> str:
        return f"{sum(values) / len(values):.2f}" if values else "n/a"

    made = [r for r in runs if r.outcome == "space"]
    nos = [r for r in runs if r.kind == Kind.NOT_A_SPACE]
    asks = [r for r in runs if r.kind == Kind.ASK]
    facts = [r for r in runs if r.facts_ok is not None]
    retries = sum(max(r.calls - 1, 0) for r in runs)
    invented = sum(len(r.invented) for r in runs)
    shown = [
        (
            "Said not a space, when it should",
            _ratio(sum(r.outcome == "not_a_space" for r in nos), nos),
        ),
        ("Asked one question, when it should", _ratio(sum(r.outcome == "ask" for r in asks), asks)),
        ("Expected facts all in the draft", _ratio(sum(bool(r.facts_ok) for r in facts), facts)),
        ("First answer passed every check", _ratio(sum(r.first_try_ok for r in made), made)),
        ("Ended on the list and notes fallback", _ratio(sum(r.fallback for r in made), made)),
        (
            "Proposed by the model, not in the request, removed by code",
            f"{invented} in {sum(bool(r.invented) for r in runs)} runs",
        ),
        ("Model calls", f"{sum(r.calls for r in runs)} in {len(runs)} runs, {retries} retries"),
        ("Seconds a case", mean([r.seconds for r in runs])),
        ("Adds up read right", _adds_up_line(runs)),
        ("Passed", _ratio(sum(r.passed for r in runs), runs)),
    ]
    lines += ["", "Also shown (not gates):", ""] + [f"- {name}: {value}" for name, value in shown]
    by_subject: dict[str, list[CaseRun]] = defaultdict(list)
    for run in runs:
        by_subject[run.subject].append(run)
    lines += ["", "| Subject | Cases passed |", "|---|---|"]
    lines += [
        f"| {s} | {sum(r.passed for r in rs)}/{len(rs)} |" for s, rs in sorted(by_subject.items())
    ]
    bad = failing(runs)
    lines += ["", "Failing cases:" if bad else "No case failed in any round."]
    lines += bad
    return "\n".join(lines)


# --- running -----------------------------------------------------------------------------------


async def run_rounds(
    cases: Sequence[SpaceCase],
    composer: Composes,
    *,
    repeat: int,
    concurrency: int,
    today: date = TODAY,
    currency: str = CURRENCY,
) -> list[CaseRun]:
    """Every case ``repeat`` times, ``concurrency`` at a time. A case that raises is a failed
    run, not a stopped evaluation."""
    gate = asyncio.Semaphore(max(1, concurrency))

    async def one(case: SpaceCase, n: int) -> CaseRun:
        async with gate:
            started = time.monotonic()
            try:
                comp = await composer.compose(case.request, today=today, currency=currency)
            except Exception as exc:
                run = failed(case, n, exc, time.monotonic() - started)
            else:
                run = grade(case, comp, round_no=n, seconds=time.monotonic() - started, today=today)
            print("." if run.passed else "F", end="", flush=True)
            return run

    runs: list[CaseRun] = []
    for n in range(1, repeat + 1):
        runs += await asyncio.gather(*(one(c, n) for c in cases))
    print(flush=True)
    return runs


async def main(
    cases: list[SpaceCase],
    *,
    composer: Composes,
    model_label: str,
    repeat: int,
    concurrency: int,
    out: Path,
) -> int:
    print(f"{model_label}: {len(cases)} cases x {repeat}", flush=True)
    runs = await run_rounds(cases, composer, repeat=repeat, concurrency=concurrency)
    report = markdown(runs, model_label, repeat)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    safe = model_label.replace("/", "_").replace(":", "_").replace(" ", "_")
    await asyncio.to_thread(out.mkdir, parents=True, exist_ok=True)
    payload = {
        "area": "spaces",
        "model": model_label,
        "repeat": repeat,
        "today": TODAY.isoformat(),
        "gates": [asdict(score(r)) for r in rounds_of(runs)],
        "runs": [r.as_json() for r in runs],
    }
    text = json.dumps(payload, indent=2, default=str)
    await asyncio.to_thread((out / f"{stamp}-spaces-{safe}.json").write_text, text)
    await asyncio.to_thread((out / f"{stamp}-spaces-report.md").write_text, report + "\n")
    print(report)
    return 0
