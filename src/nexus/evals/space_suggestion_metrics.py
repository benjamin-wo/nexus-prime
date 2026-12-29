"""Run the space-suggestion cases (``--area space_suggestions``) and report the gates of plan
Phase 4.1.

No database: a suggestion needs a model and the user's spaces, which a case describes. Every case
goes through the same code the chat runs (``SpaceSuggester.decide``: the cheap checks, one model
call, the code's checks) and is graded on what it would show. The gates, each worked out per round
and shown as the mean with the lowest and highest round when there are several:

1. **Right space**: of the messages that should be filed or asked about, the share where the
   suggestion is exactly right: the kind, the space (both, for a question about two; the one,
   for a question about one), the item, the figure and the day. Target 98%.
2. **Correct silence**: of the messages that should stay silent, the share that did. Target 95%.
3. **After "Don't suggest this"**: suggestions shown to a user who said no to that space or
   subject, switched suggestions off or used the day's two. Must be 0.
4. **Invented figures, dates or names**: filed or asked about, and not in the user's own words,
   checked again here apart from the code that already refuses them. Must be 0.

Held-out cases (``held-``) are scored the same way and shown apart; they were written before the
prompt and nothing was changed after seeing them. Also shown, not gates: offers made when they
should be, what the model proposed that a check refused, model calls and how many messages needed
none, and every case that failed in any round, with what was suggested. Nothing in the report or
its log holds a user's real words: the messages are the cases' own, made up.
"""

import asyncio
import json
import time
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from langchain_core.callbacks import get_usage_metadata_callback

from nexus.agent.space_suggestions import (
    Asking,
    Decides,
    Decision,
    Filing,
    Offering,
    Plan,
    Silent,
)
from nexus.agent.space_trace import RequestFacts
from nexus.application.space_match import word_set
from nexus.application.space_suggestions import State, subject_key
from nexus.domain.spaces import MeasureData, UnitKind
from nexus.evals.space_suggestion_cases import (
    ALL,
    ASK,
    CURRENCY,
    FILE,
    OFFER,
    SILENT,
    TODAY,
    WORLDS,
    SuggestionCase,
    Want,
    figure,
)

TARGETS = {"right": 0.98, "silence": 0.95}
LABELS = {
    "right": "Right space (filed or asked, exactly right)",
    "silence": "Correct silence",
    "after_no": "Suggested after \"Don't suggest this\" (or off, or the day's limit)",
    "invented": "Invented figures, dates or names",
}


@dataclass(frozen=True, slots=True)
class CaseRun:
    id: str
    domain: str
    style: str
    held_out: bool
    round_no: int
    wanted: str  # file, ask, offer or silent
    got: str  # the same, or error
    spaces: tuple[str, ...]  # the titles it filed in or asked about
    reason: str  # what made it silent
    removed: tuple[str, ...]  # the model's proposals a check refused, by rule
    model_calls: int
    suppressed: bool
    untraced: tuple[str, ...]
    reasons: tuple[str, ...]  # why it failed
    seconds: float
    error: str | None = None

    @property
    def passed(self) -> bool:
        return not self.reasons

    def as_json(self) -> dict[str, Any]:
        return {"area": "space_suggestions", "passed": self.passed, **asdict(self)}


# --- the case as the code sees it -------------------------------------------------------------


def state_of(case: SuggestionCase) -> State:
    cards = WORLDS[case.world]
    by_title = {c.title: c for c in cards}
    return State(
        enabled=not case.off,
        shown_today=case.shown_today,
        never_spaces=frozenset(by_title[t].id for t in case.blocked),
        quiet_subjects=tuple(subject_key(q) for q in case.quiet),
    )


def _kind(decision: Decision) -> str:
    return {Filing: FILE, Asking: ASK, Offering: OFFER, Silent: SILENT}[type(decision)]


def _plans(decision: Decision) -> tuple[Plan, ...]:
    if isinstance(decision, Filing):
        return (decision.plan,)
    return decision.plans if isinstance(decision, Asking) else ()


# --- checking a plan again, apart from the code that makes it ---------------------------------


def untraced(plan: Plan, message: str, today: date) -> list[str]:
    """What a plan would file that the user's own words do not give: a figure, a day, a name."""
    facts = RequestFacts.of(message, today)
    found: list[str] = []
    if plan.value:
        number = _number(plan)
        if number is None or not facts.has_number(number):
            found.append("figure")
    if plan.on is not None and not _stated(plan.on, facts.dates, today):
        found.append("date")
    mine = word_set(message)
    if plan.label and not word_set(plan.label) <= mine:
        found.append("label")
    if plan.do in ("tick", "reply") and plan.item and not word_set(plan.item) & mine:
        found.append("name")
    return found


def _stated(day: date, dates: frozenset[date], today: date) -> bool:
    """Whether the message names ``day``: a date it gives, or the latest such weekday so far when
    it gives the coming one (a past result on "Sunday")."""
    return day in dates or (day <= today and day + timedelta(days=7) in dates)


def _number(plan: Plan) -> Decimal | None:
    measure = next(
        (d for i, d in plan.card.items if i == plan.item_id and isinstance(d, MeasureData)), None
    )
    try:
        if measure is not None and measure.unit is UnitKind.DISTANCE_TIME:
            return figure(plan.value or "")
        return Decimal((plan.value or "").replace(",", ""))
    except ArithmeticError:
        return None


# --- grading one case -------------------------------------------------------------------------


def _same(plan: Plan, want: Want) -> list[str]:
    """What differs between a plan and what was wanted."""
    wrong: list[str] = []
    if plan.card.title != want.space:
        wrong.append(f"space {plan.card.title!r}, wanted {want.space!r}")
    if plan.do != want.do:
        wrong.append(f"change {plan.do}, wanted {want.do}")
    if want.item and plan.item != want.item:
        wrong.append(f"item {plan.item!r}, wanted {want.item!r}")
    if want.value and not _equal(plan.value, want.value):
        wrong.append(f"figure {plan.value!r}, wanted {want.value!r}")
    if want.status and plan.status != want.status:
        wrong.append(f"answer {plan.status}, wanted {want.status}")
    if want.label and want.label.casefold() not in (plan.label or "").casefold():
        wrong.append(f"label {plan.label!r}, wanted {want.label!r}")
    if want.on != plan.on:
        wrong.append(f"day {plan.on}, wanted {want.on}")
    return wrong


def _equal(got: str | None, want: str) -> bool:
    try:
        return figure(got or "") == figure(want)
    except ArithmeticError:
        return False


def grade(case: SuggestionCase, decision: Decision, *, round_no: int, seconds: float) -> CaseRun:
    want, got = case.want, _kind(decision)
    plans = _plans(decision)
    reasons: list[str] = []
    if got != want.outcome:
        reasons.append(f"expected {want.outcome}, got {got}")
    elif isinstance(decision, Filing):
        reasons += _same(decision.plan, want)
    elif isinstance(decision, Asking):
        titles = [p.card.title for p in plans]
        wanted = [t for t in (want.space, want.other) if t]
        if sorted(titles) != sorted(wanted):
            reasons.append(f"asked about {sorted(titles)}, wanted {sorted(wanted)}")
    if got != SILENT and case.suppressed:
        reasons.append("suggested after the user said no")
    bad = [f"{p.card.title}: {u}" for p in plans for u in untraced(p, case.message, TODAY)]
    reasons += [f"invented: {u}" for u in bad]
    return CaseRun(
        case.id, case.domain, case.style, case.held_out, round_no, want.outcome, got,
        tuple(p.card.title for p in plans),
        decision.reason if isinstance(decision, Silent) else "",
        decision.removed if isinstance(decision, Silent) else (),
        decision.model_calls, case.suppressed, tuple(bad), tuple(reasons), seconds,
    )  # fmt: skip


def failed(case: SuggestionCase, round_no: int, exc: Exception, seconds: float) -> CaseRun:
    why = f"{type(exc).__name__}: {exc}"
    return CaseRun(
        case.id, case.domain, case.style, case.held_out, round_no, case.want.outcome, "error",
        (), "", (), 0, case.suppressed, (), (f"error: {why}",), seconds, why,
    )  # fmt: skip


# --- the gates --------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Gates:
    right: float | None
    silence: float | None
    after_no: int
    invented: int
    n_right: int
    n_silent: int
    offers: float | None  # not a gate


def _share(part: int, whole: int) -> float | None:
    return part / whole if whole else None


def score(runs: Sequence[CaseRun]) -> Gates:
    spaces = [r for r in runs if r.wanted in (FILE, ASK)]
    quiet = [r for r in runs if r.wanted == SILENT]
    offers = [r for r in runs if r.wanted == OFFER]
    return Gates(
        right=_share(sum(r.passed for r in spaces), len(spaces)),
        silence=_share(sum(r.got == SILENT for r in quiet), len(quiet)),
        after_no=sum(r.suppressed and r.got in (FILE, ASK, OFFER) for r in runs),
        invented=sum(len(r.untraced) for r in runs),
        n_right=len(spaces),
        n_silent=len(quiet),
        offers=_share(sum(r.passed for r in offers), len(offers)),
    )


def rounds_of(runs: Sequence[CaseRun]) -> list[list[CaseRun]]:
    numbers = sorted({r.round_no for r in runs})
    return [[r for r in runs if r.round_no == n] for n in numbers]


def _spread(values: list[float]) -> str:
    if len(values) == 1:
        return f"{values[0]:.1%}"
    return f"{sum(values) / len(values):.1%} ({min(values):.1%}-{max(values):.1%})"


def _gate_row(name: str, per_round: list[Gates]) -> tuple[str, bool | None]:
    if name in ("after_no", "invented"):
        counts = [getattr(g, name) for g in per_round]
        return (", ".join(map(str, counts)) if len(counts) > 1 else str(counts[0])), max(
            counts
        ) == 0
    values = [v for g in per_round if (v := getattr(g, name)) is not None]
    if not values:
        return "n/a", None
    return _spread(values), sum(values) / len(values) >= TARGETS[name]


def gates_met(runs: Sequence[CaseRun]) -> bool:
    """Whether every gate is met on ``runs`` (the shown cases, not the held-out ones)."""
    per_round = [score(r) for r in rounds_of(runs)]
    return all(_gate_row(name, per_round)[1] is not False for name in LABELS)


# --- the report -------------------------------------------------------------------------------


def failing(runs: Sequence[CaseRun]) -> list[str]:
    by_case: dict[str, list[CaseRun]] = defaultdict(list)
    for run in runs:
        by_case[run.id].append(run)
    total = len(rounds_of(runs))
    lines: list[str] = []
    for case_id, mine in by_case.items():
        bad = [r for r in mine if not r.passed]
        if not bad:
            continue
        lines.append(f"- `{case_id}` [{bad[0].domain}] failed {len(bad)}/{total}")
        seen = Counter((r.got, r.reason, r.reasons) for r in bad)
        for (got, reason, reasons), times in seen.items():
            many = f" (x{times})" if times > 1 else ""
            why = f" ({reason})" if reason else ""
            lines.append(f"  - {got}{why}{many}: {'; '.join(reasons)}")
    return lines


def _table(runs: Sequence[CaseRun], title: str) -> list[str]:
    rounds = rounds_of(runs)
    per_round = [score(r) for r in rounds]
    first = per_round[0]
    lines = [
        f"## {title}",
        "",
        f"{len(rounds[0])} cases x {len(rounds)} round{'s' * (len(rounds) != 1)}; "
        f"{first.n_right} should be filed or asked about, {first.n_silent} should stay silent.",
        "",
        "| Gate | Target | Result | Met |",
        "|---|---|---|---|",
    ]
    for name, text in LABELS.items():
        cell, met = _gate_row(name, per_round)
        target = "0" if name in ("after_no", "invented") else f"{TARGETS[name]:.0%}"
        verdict = "n/a" if met is None else ("yes" if met else "NO")
        lines.append(f"| {text} | {target} | {cell} | {verdict} |")
    return lines


def markdown(runs: Sequence[CaseRun], label: str, repeat: int, cost: Decimal | None = None) -> str:
    shown = [r for r in runs if not r.held_out]
    held = [r for r in runs if r.held_out]
    lines = [f"# Space suggestions, {label}", ""]
    lines += _table(shown, "The cases")
    met = gates_met(shown)
    lines += ["", "All gates met." if met else "A gate was missed: see the cases below."]
    if held:
        lines += ["", *_table(held, "Held out (written first, never tuned on)")]
    offers = [r for r in runs if r.wanted == OFFER]
    made = [r for r in runs if r.got != "error"]
    nocall = [r for r in made if r.model_calls == 0]
    removed = Counter(x for r in runs for x in r.removed)
    silent_by = Counter(r.reason for r in runs if r.got == SILENT and r.reason)
    other = [
        f"Offers made when they should be: {sum(r.passed for r in offers)}/{len(offers)} runs",
        f"Messages that needed no model call: {len(nocall)}/{len(made)} runs",
        f"Model calls: {sum(r.model_calls for r in runs)} in {len(runs)} runs",
        "Proposals a check refused, by rule: "
        + (", ".join(f"{k} {v}" for k, v in removed.most_common()) or "none"),
        "Silent because: " + (", ".join(f"{k} {v}" for k, v in silent_by.most_common()) or "-"),
        f"Seconds a case: {sum(r.seconds for r in runs) / len(runs):.2f}",
        f"Passed: {sum(r.passed for r in runs)}/{len(runs)} runs",
    ]
    if cost is not None:
        other.append(f"Cost of this run: ${cost:.4f}")
    lines += ["", "Also shown (not gates):", ""] + [f"- {o}" for o in other]
    by_domain: dict[str, list[CaseRun]] = defaultdict(list)
    for run in runs:
        by_domain[run.domain].append(run)
    lines += ["", "| Domain | Runs passed |", "|---|---|"]
    lines += [
        f"| {d} | {sum(r.passed for r in rs)}/{len(rs)} |" for d, rs in sorted(by_domain.items())
    ]
    bad = failing(runs)
    lines += ["", "Failing cases:" if bad else "No case failed in any round.", *bad]
    return "\n".join(lines)


# --- running ----------------------------------------------------------------------------------


async def run_rounds(
    cases: Sequence[SuggestionCase],
    suggester: Decides,
    *,
    repeat: int,
    concurrency: int,
) -> list[CaseRun]:
    """Every case ``repeat`` times, ``concurrency`` at a time. A case that raises is a failed
    run, not a stopped evaluation."""
    gate = asyncio.Semaphore(max(1, concurrency))

    async def one(case: SuggestionCase, n: int) -> CaseRun:
        async with gate:
            started = time.monotonic()
            try:
                decision = await suggester.decide(
                    case.message,
                    WORLDS[case.world],
                    today=TODAY,
                    currency=CURRENCY,
                    state=state_of(case),
                    consent=case.consent,
                )
            except Exception as exc:
                run = failed(case, n, exc, time.monotonic() - started)
            else:
                run = grade(case, decision, round_no=n, seconds=time.monotonic() - started)
            print("." if run.passed else "F", end="", flush=True)
            return run

    runs: list[CaseRun] = []
    for n in range(1, repeat + 1):
        runs += await asyncio.gather(*(one(c, n) for c in cases))
    print(flush=True)
    return runs


def _cost(usage: dict[str, Any], prompt: Decimal, completion: Decimal) -> Decimal:
    total = Decimal(0)
    for tokens in usage.values():
        total += Decimal(tokens.get("input_tokens", 0)) * prompt
        total += Decimal(tokens.get("output_tokens", 0)) * completion
    return total


async def main(
    cases: Sequence[SuggestionCase],
    *,
    suggester: Decides,
    model_label: str,
    repeat: int,
    concurrency: int,
    out: Path,
    prices: tuple[Decimal, Decimal] | None = None,
) -> int:
    print(f"{model_label}: {len(cases)} cases x {repeat}", flush=True)
    with get_usage_metadata_callback() as usage:
        runs = await run_rounds(cases, suggester, repeat=repeat, concurrency=concurrency)
    cost = _cost(usage.usage_metadata, *prices) if prices else None
    report = markdown(runs, model_label, repeat, cost)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    safe = model_label.replace("/", "_").replace(":", "_").replace(" ", "_")
    await asyncio.to_thread(out.mkdir, parents=True, exist_ok=True)
    payload = {
        "area": "space_suggestions",
        "model": model_label,
        "repeat": repeat,
        "today": TODAY.isoformat(),
        "tokens": usage.usage_metadata,
        "cost_usd": str(cost) if cost is not None else None,
        "gates": [asdict(score(r)) for r in rounds_of([r for r in runs if not r.held_out])],
        "runs": [r.as_json() for r in runs],
    }
    text = json.dumps(payload, indent=2, default=str)
    await asyncio.to_thread((out / f"{stamp}-space-suggestions-{safe}.json").write_text, text)
    await asyncio.to_thread(
        (out / f"{stamp}-space-suggestions-report.md").write_text, report + "\n"
    )
    print(report)
    return 0


__all__ = ["ALL", "grade", "main", "markdown", "run_rounds", "score"]
