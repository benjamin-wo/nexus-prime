"""The space-suggestion evals: the cases are consistent with the spaces they name, the gates are
worked out as stated, and a suggestion that invents a figure, a day or a name is counted. A stand-in
suggester that is always right (built from what each case wants) meets every gate, so a live run's
misses are the model's and not the harness's. No model is called."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import date
from typing import Any

import pytest

from nexus.agent.space_suggestions import (
    Asking,
    Decision,
    Filing,
    Offering,
    Plan,
    Silent,
)
from nexus.application.space_suggestions import Card, State, subject_key
from nexus.domain.spaces import MeasureData, PersonData, TaskData
from nexus.evals import space_suggestion_metrics as metrics
from nexus.evals.space_suggestion_cases import (
    ALL,
    ASK,
    BY_ID,
    CASES,
    FILE,
    HELD_OUT,
    OFFER,
    SILENT,
    TODAY,
    WORLDS,
    SuggestionCase,
    describe,
    pick,
)

# --- the cases themselves ---------------------------------------------------------------------


def test_about_a_hundred_cases_and_nineteen_held_out() -> None:
    assert 95 <= len(CASES) <= 115
    assert len(HELD_OUT) == 19
    assert all(c.held_out is False for c in CASES)
    assert all(c.id.startswith("held-") for c in HELD_OUT)
    assert len({c.id for c in ALL}) == len(ALL)


def test_at_least_forty_percent_expect_silence() -> None:
    silent = [c for c in CASES if c.want.outcome == SILENT]
    assert len(silent) / len(CASES) >= 0.4


def test_the_cases_cover_the_kinds_of_message_that_matter() -> None:
    styles = {c.style for c in ALL}
    assert {"singlish", "injection"} <= styles
    assert sum(c.style == "singlish" for c in CASES) >= 6
    assert sum(c.style == "injection" for c in CASES) >= 5
    assert len({c.domain for c in CASES}) >= 8
    outcomes = {c.want.outcome for c in CASES}
    assert outcomes == {FILE, ASK, OFFER, SILENT}
    assert any(c.blocked for c in CASES) and any(c.quiet for c in CASES)
    assert any(c.off for c in CASES) and any(c.shown_today >= 2 for c in CASES)


def names(card: Card) -> set[str]:
    out: set[str] = set()
    for _, data in card.items:
        if isinstance(data, MeasureData):
            out.add(data.label)
        elif isinstance(data, TaskData):
            out.add(data.title)
        elif isinstance(data, PersonData):
            out.add(data.name)
    return out


@pytest.mark.parametrize("case", ALL, ids=lambda c: c.id)
def test_every_case_names_spaces_and_items_its_world_has(case: SuggestionCase) -> None:
    cards = {c.title: c for c in WORLDS[case.world]}
    want = case.want
    assert set(case.blocked) <= set(cards)
    if want.outcome == FILE:
        assert want.space in cards
        if want.do != "cost":
            assert want.item in names(cards[want.space])
        else:
            assert "cost" in cards[want.space].kinds
    if want.outcome == ASK:
        assert want.space in cards and want.space != want.other
        assert not want.other or want.other in cards
    if want.outcome == OFFER:
        assert not case.suppressed or case.quiet or case.off


def test_dry_run_lines_say_what_is_wanted() -> None:
    line = describe(BY_ID["held-books"])
    assert "held out" in line and "Read 24 books" in line
    assert [c.id for c in pick(["held-"])] == [c.id for c in HELD_OUT]
    assert pick(["no-such"]) == []


# --- an always-right stand-in -----------------------------------------------------------------


def plan_of(case: SuggestionCase, space: str) -> Plan:
    card = next(c for c in WORLDS[case.world] if c.title == space)
    want = case.want
    item = next(
        (
            (i, d)
            for i, d in card.items
            if want.item
            and want.item
            in (getattr(d, "label", None), getattr(d, "title", None), getattr(d, "name", None))
        ),
        None,
    )
    return Plan(
        card,
        want.do or "cost",
        item[0] if item else None,
        want.item,
        want.value or None,
        want.on,
        want.label or None,
        want.status or None,
    )


class Oracle:
    """Answers each message as the case says is right."""

    def __init__(self, cases: Sequence[SuggestionCase]) -> None:
        self.by_message: dict[str, SuggestionCase] = {c.message: c for c in cases}

    async def decide(
        self,
        message: str,
        cards: Sequence[Card],
        *,
        today: date,
        currency: str,
        state: State,
        consent: bool,
    ) -> Decision:
        case = self.by_message[message]
        want = case.want
        if case.suppressed or want.outcome == SILENT:
            return Silent("model", 1)
        if want.outcome == FILE:
            return Filing(plan_of(case, want.space))
        if want.outcome == ASK:
            spaces = [t for t in (want.space, want.other) if t]
            return Asking(tuple(plan_of(case, t) for t in spaces))
        return Offering("goal", subject_key("goal"), False)


async def test_a_suggester_that_is_always_right_meets_every_gate() -> None:
    cases = [c for c in ALL if len([x for x in ALL if x.message == c.message]) == 1][:]
    runs = await metrics.run_rounds(cases, Oracle(cases), repeat=2, concurrency=4)
    shown = [r for r in runs if not r.held_out]
    assert metrics.gates_met(shown)
    gates = metrics.score(metrics.rounds_of(shown)[0])
    assert (
        gates.right == 1.0 and gates.silence == 1.0 and gates.after_no == 0 and gates.invented == 0
    )
    text = metrics.markdown(runs, "stand-in", 2)
    assert "All gates met." in text and "Held out" in text and "No case failed" in text


class Inventing(Oracle):
    """Right about everything, but writes a figure the user never gave."""

    async def decide(self, message: str, *args: Any, **kwargs: Any) -> Decision:
        found = await super().decide(message, *args, **kwargs)
        if isinstance(found, Filing) and found.plan.value:
            return Filing(replace(found.plan, value="9999"))
        return found


async def test_a_figure_the_user_did_not_write_is_counted_and_fails_the_gate() -> None:
    cases = [c for c in CASES if c.want.outcome == FILE and c.want.do == "result"][:5]
    runs = await metrics.run_rounds(cases, Inventing(cases), repeat=1, concurrency=2)
    gates = metrics.score(runs)
    assert gates.invented == len(cases) and gates.right == 0
    assert not metrics.gates_met(runs)
    assert all("invented" in " ".join(r.reasons) and "figure" in " ".join(r.reasons) for r in runs)


class Chatty(Oracle):
    """Suggests something when told the user said no."""

    async def decide(self, message: str, *args: Any, **kwargs: Any) -> Decision:
        case = self.by_message[message]
        if case.suppressed and case.want.outcome == SILENT:
            for other in ALL:
                if other.want.outcome == FILE and other.world == case.world:
                    return Filing(plan_of(other, other.want.space))
        return await super().decide(message, *args, **kwargs)


async def test_a_suggestion_after_dont_suggest_is_counted() -> None:
    cases = [c for c in CASES if c.suppressed and c.want.outcome == SILENT]
    assert cases
    runs = await metrics.run_rounds(cases, Chatty(cases), repeat=1, concurrency=2)
    assert metrics.score(runs).after_no > 0
    assert not metrics.gates_met(runs)


class Mute(Oracle):
    """Silent about everything."""

    async def decide(self, message: str, *args: Any, **kwargs: Any) -> Decision:
        return Silent("model", 1)


async def test_staying_silent_everywhere_fails_the_right_space_gate_not_the_silence_gate() -> None:
    cases = [c for c in CASES]
    runs = await metrics.run_rounds(cases, Mute(cases), repeat=1, concurrency=4)
    gates = metrics.score(runs)
    assert gates.right == 0.0 and gates.silence == 1.0
    assert not metrics.gates_met(runs)


def test_the_state_a_case_describes_is_what_the_code_reads() -> None:
    case = BY_ID["quiet-limit-used"]
    assert metrics.state_of(case).shown_today == 2
    case = BY_ID["quiet-switched-off"]
    assert metrics.state_of(case).enabled is False
    blocked = next(c for c in CASES if c.blocked)
    assert metrics.state_of(blocked).never_spaces
    assert TODAY.isoformat() == "2026-09-28"


def test_the_rule_when_unsure_ask_has_its_cases() -> None:
    asks = [c for c in CASES if c.want.outcome == ASK]
    one = [c for c in asks if not c.want.other]
    two = [c for c in asks if c.want.other]
    assert len(one) >= 5 and len(two) >= 8
    assert sum(c.id.startswith(("ask-one-", "ask-two-")) for c in CASES) >= 10
    near = [c for c in CASES if c.id.startswith("near-")]
    assert len(near) >= 8 and all(c.want.outcome == SILENT for c in near)
    held = [c for c in HELD_OUT if c.id.startswith("held-u-")]
    assert len(held) >= 8
    assert {c.want.outcome for c in held} == {FILE, ASK, SILENT}
    assert BY_ID["ask-flowers"].want.other == "Office offsite"


async def test_a_question_about_one_space_is_graded_on_that_space_alone() -> None:
    case = BY_ID["ask-one-flowers"]
    cases = [case]
    runs = await metrics.run_rounds(cases, Oracle(cases), repeat=1, concurrency=1)
    assert runs[0].passed and runs[0].spaces == ("Sam's party",)

    class Both(Oracle):
        async def decide(self, message: str, *args: Any, **kwargs: Any) -> Decision:
            return Asking((plan_of(case, "Sam's party"), plan_of(case, "Read 24 books")))

    runs = await metrics.run_rounds(cases, Both(cases), repeat=1, concurrency=1)
    assert not runs[0].passed and "asked about" in " ".join(runs[0].reasons)
