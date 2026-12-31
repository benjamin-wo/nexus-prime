"""Will I make it, and is it over? Both worked out from what a space already holds (ADR 0009).
Pure functions, no I/O, nothing stored: they are read again every time a space is drawn, so a
change, an Undo or a new target moves them at once.

**Pace** is one sentence about the goal date, or ``None``. It is said only when the evidence
supports it, and it is never discouraging, never advice and never a cheerful guess:

- the space is active, its goal date is still ahead (not today), and some measure has a target
  that is not reached yet. With several, the one shown by the earliest block of the layout;
- at least 3 results, on 3 different days, spanning at least 7 days, none dated after today;
- the latest result is at most ``STALE_DAYS`` (10) days old, or the pace is out of date;
- the results are going toward the target. Flat, or the wrong way: nothing is said;
- a measure with no better direction (a free number) says nothing, as the trend block does.

How the pace is found, the simplest honest way for each kind of measure:

- Results that add up (books read, money put aside): the rate of the running total from the end
  of the first day to today, in units a day. The first day's total is where counting starts, so
  nothing before the first result is assumed.
- Results that stand alone (best counts, times, a weight): a Theil-Sen line through the results,
  the median of the slopes between every two results on different days and the median
  intercept, so one odd day does not turn it. Where the line stands today never matters: only
  where it crosses the target, and never earlier than tomorrow.

Then, with ``end`` the day the target is reached at that pace, or the goal date if that comes
first: if the target is reached by the goal date the sentence says on which day and how many days
before the date ("At this pace you reach 50 around 12 Feb, 9 days before your date."); otherwise
where the pace puts the figure on the goal date, rounded the cautious way and always short of the
target ("At this pace you'd be at about 44 of 50 by 29 Jan."), and only when that is at least
three quarters of the way from where the measure began to the target. Anything less is not said.
With more than one target the sentence starts with the name of the measure it is about.
Nothing is projected further ahead than 3 times the days since the first result, or 180 days.

**Finish** is the page's closing note, or ``None``:

- *reached*: the space has at least one measure with a target and a direction, and every one has
  its standing (the same standing the blocks show: the sum for results that add up, otherwise the
  best) at or past the target. It says "Target reached, 5 days early" (or "... on the day",
  or "... on Tue 5 Jan" when late or with no goal date), counted from the day the last of them
  first met its target. It offers a new target.
- *passed*: the goal date is before today and it is not reached; this includes a space with no
  targets at all, such as a party. A one-line recap of facts the space holds (the best or total
  against each target, tasks done, money spent against the budget), and the question "How did it
  go?" until a note was created on or after the goal date.
- an archived space, and a space with neither a goal date nor a target, has none.

A space that tracks the body, with the user in numbers-free mode, gets no pace and no recap.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from statistics import median
from typing import Literal

from nexus.domain.blocks import ItemKind, live_blocks, resolve_items
from nexus.domain.money import Money
from nexus.domain.space_blocks import (
    RenderContext,
    day_text,
    measure_text,
    standing,
)
from nexus.domain.space_costs import count_costs
from nexus.domain.spaces import (
    Better,
    CostData,
    Item,
    MeasureData,
    NoteData,
    ResultData,
    Space,
    SpaceStatus,
    TaskData,
    UnitKind,
    block_items,
)

MIN_RESULTS = 3
MIN_DAYS = 3
MIN_SPAN_DAYS = 7
STALE_DAYS = 10
HORIZON_FACTOR = 3  # never project further ahead than this many times the days gone by
MAX_HORIZON_DAYS = 180
WORTH_SAYING = Decimal("0.75")  # of the way to the target, below which a short pace is not said
MAX_RECAP_MEASURES = 2
MAX_RECAP_FACTS = 3

PASSED_TITLE = "The date has passed"


@dataclass(frozen=True, slots=True)
class Finish:
    state: Literal["reached", "passed"]
    title: str
    recap: str | None
    ask: bool  # "How did it go?" is still to be asked
    measure_id: str | None  # reached: the measure to set a new target on


@dataclass(frozen=True, slots=True)
class Progress:
    pace: str | None
    finish: Finish | None


NOTHING = Progress(None, None)


# --- reading the space ------------------------------------------------------------------------


def _targeted(space: Space, items: Sequence[Item]) -> list[tuple[Item, MeasureData]]:
    """The measures that have a target, the ones the layout shows first coming first, then any
    the layout does not show, in the order the space lists them."""
    facts = block_items(items)
    by_id = {str(i.id): i for i in items}
    order: list[str] = []
    for entry in live_blocks(space.layout, facts):
        order += [f.id for f in resolve_items(entry, facts) if f.kind is ItemKind.MEASURE]
    order += [str(i.id) for i in items if isinstance(i.data, MeasureData)]
    seen: set[str] = set()
    found: list[tuple[Item, MeasureData]] = []
    for ident in order:
        item = by_id[ident]
        if ident in seen or not isinstance(item.data, MeasureData) or item.data.target is None:
            continue
        seen.add(ident)
        found.append((item, item.data))
    return found


def _results(items: Sequence[Item], measure: Item) -> list[ResultData]:
    """The measure's results, oldest day first; those on one day keep the order added."""
    found = [
        i.data for i in items if isinstance(i.data, ResultData) and i.data.measure_id == measure.id
    ]
    return sorted(found, key=lambda r: r.on)


def _direction(m: MeasureData) -> Better | None:
    return m.better  # None: a free number that does not say which way is better


def _met(m: MeasureData, value: Decimal) -> bool:
    if m.target is None:
        return False
    return value <= m.target if m.better is Better.LOWER else value >= m.target


def _first_met(m: MeasureData, results: Sequence[ResultData]) -> date | None:
    """The first day the standing met the target, counting every result up to and through it."""
    for day in sorted({r.on for r in results}):
        if _met(m, standing(m, [r for r in results if r.on <= day])):
            return day
    return None


# --- pace -------------------------------------------------------------------------------------


def _short_day(day: date, today: date) -> str:
    text = f"{day.day} {day:%b}"
    return text if day.year == today.year else f"{text} {day.year}"


def _before_date(days: int) -> str:
    if days <= 0:
        return "on your date"
    return f"{days} day before your date" if days == 1 else f"{days} days before your date"


def _round_toward_start(m: MeasureData, target: Decimal, value: Decimal) -> Decimal:
    """The figure rounded the cautious way: down when higher is better, up when lower is, so a
    projection never reads as more than it is, and never reaches the target by rounding."""
    mode = ROUND_CEILING if m.better is Better.LOWER else ROUND_FLOOR
    if m.is_time or m.unit in (UnitKind.COUNT, UnitKind.AMOUNT):
        return value.quantize(Decimal(1), rounding=mode)
    places = Decimal("0.1") if abs(target) < 100 else Decimal(1)
    return value.quantize(places, rounding=mode)


def _theil_sen(points: Sequence[tuple[int, Decimal]]) -> tuple[Decimal, Decimal] | None:
    """The slope per day and the intercept of the median line through (day, value) points."""
    slopes = [
        (y2 - y1) / (x2 - x1)
        for n, (x1, y1) in enumerate(points)
        for x2, y2 in points[n + 1 :]
        if x2 != x1
    ]
    if not slopes:
        return None
    slope = median(slopes)
    return slope, median(y - slope * x for x, y in points)


@dataclass(frozen=True, slots=True)
class _Course:
    """Where a measure is heading: ``per_day`` is how its line grows, ``anchor`` where the line
    stands on ``start_day``, ``began`` the figure it began at and ``now`` where it stands;
    ``at(day)`` is the line's figure on any day."""

    start_day: date
    began: Decimal
    now: Decimal
    per_day: Decimal
    anchor: Decimal  # the figure on ``start_day`` on the line

    def at(self, day: date) -> Decimal:
        return self.anchor + self.per_day * (day - self.start_day).days


def _adding_course(m: MeasureData, results: Sequence[ResultData], today: date) -> _Course | None:
    if m.better is not Better.HIGHER:
        return None
    first = results[0].on
    first_total = sum((r.value for r in results if r.on == first), Decimal(0))
    total = sum((r.value for r in results), Decimal(0))
    elapsed = (today - first).days
    gained = total - first_total
    if elapsed <= 0 or gained <= 0:
        return None
    rate = gained / elapsed
    # The line runs through today's total, so it carries on from where the figure stands.
    return _Course(today, Decimal(0), total, rate, total)


def _standing_course(m: MeasureData, results: Sequence[ResultData], today: date) -> _Course | None:
    first = results[0].on
    line = _theil_sen([((r.on - first).days, r.value) for r in results])
    if line is None:
        return None
    slope, intercept = line
    toward = slope < 0 if m.better is Better.LOWER else slope > 0
    if not toward:
        return None
    best = standing(m, results)
    return _Course(first, results[0].value, best, slope, intercept)


def _pace_for(
    m: MeasureData, all_results: Sequence[ResultData], space: Space, today: date
) -> str | None:
    goal, target = space.goal_date, m.target
    if goal is None or target is None:
        return None
    results = [r for r in all_results if r.on <= today]
    days = sorted({r.on for r in results})
    if (
        len(results) < MIN_RESULTS
        or len(days) < MIN_DAYS
        or (days[-1] - days[0]).days < MIN_SPAN_DAYS
    ):
        return None
    if (today - days[-1]).days > STALE_DAYS:
        return None
    if m.adds_up:
        course = _adding_course(m, results, today)
    else:
        course = _standing_course(m, results, today)
    if course is None or course.per_day == 0:
        return None

    # The day the line meets the target, counted from today: never today or earlier.
    cross = (target - course.anchor) / course.per_day  # days from the anchor day
    reach_in = math.ceil(cross) - (today - course.start_day).days
    elapsed = (today - days[0]).days
    horizon = min(MAX_HORIZON_DAYS, HORIZON_FACTOR * elapsed)

    if reach_in > 0:
        reach_day = today + timedelta(days=reach_in)
        if reach_day <= goal:
            if reach_in > horizon:
                return None
            gap = _before_date((goal - reach_day).days)
            return (
                f"At this pace you reach {measure_text(m, target)} around "
                f"{_short_day(reach_day, today)}, {gap}."
            )
    if (goal - today).days > horizon:
        return None
    at_goal = course.at(goal)
    # Where the pace puts the figure, never behind where it already stands.
    projected = (
        max(at_goal, course.now) if m.better is not Better.LOWER else min(at_goal, course.now)
    )
    span = target - course.began
    if span == 0 or (projected - course.began) / span < WORTH_SAYING:
        return None
    if _met(m, projected):  # would have been caught above; never say "short" of a met target
        return None
    shown = _round_toward_start(m, target, projected)
    if _met(m, shown):
        return None
    when = _short_day(goal, today)
    if m.unit in (UnitKind.COUNT, UnitKind.AMOUNT):
        figures = f"{measure_text(m, shown)} of {measure_text(m, target)}"
        return f"At this pace you'd be at about {figures} by {when}."
    return (
        f"At this pace you'd be at about {measure_text(m, shown)} by {when}, "
        f"against your target of {measure_text(m, target)}."
    )


# --- finish -----------------------------------------------------------------------------------


def _count(n: int, word: str) -> str:
    return f"{n} {word}" if n == 1 else f"{n} {word}s"


def _early(goal: date | None, reached_on: date, today: date, targets: int) -> str:
    """Says the target was reached, never that it is all over: the day itself may be ahead."""
    said = "Target reached" if targets == 1 else "Targets reached"
    if goal is None or reached_on > goal:
        return f"{said} on {day_text(reached_on, today)}"
    days = (goal - reached_on).days
    return f"{said} on the day" if days == 0 else f"{said}, {_count(days, 'day')} early"


def _amount(money: Money) -> str:
    return str(money).rsplit(" ", 1)[0]


def _measure_recap(m: MeasureData, results: Sequence[ResultData], many: bool) -> str | None:
    """ "Best 48 of 50", "38 of 50", "Best 15:40, target 15:00", "Lowest 72 kg, target 70 kg":
    where the measure stands against its target. A measure with no better direction has none."""
    if not results or m.target is None or m.better is None:
        return None
    here, there = measure_text(m, standing(m, results)), measure_text(m, m.target)
    if m.adds_up:
        text = f"{here} of {there}"
    elif m.better is Better.LOWER:
        text = f"{'best' if m.is_time else 'lowest'} {here}, target {there}"
    else:
        text = f"best {here} of {there}"
    return f"{m.label}: {text}" if many else text[:1].upper() + text[1:]


def _money_recap(space: Space, items: Sequence[Item], ctx: RenderContext) -> str | None:
    costs = [i for i in items if isinstance(i.data, CostData)]
    if not costs:
        return None
    budget = space.budget
    currency, lines, _ = count_costs(
        costs, ctx.ledger, ctx.paid_on, budget.currency if budget else None, ctx.home_currency
    )
    paid = sum((line.paid for line in lines), Money.zero(currency))
    if paid.is_zero:
        return None
    if budget is not None:
        return f"{_amount(paid)} of {budget} spent"
    return f"{paid} spent"


def _recap(
    space: Space,
    items: Sequence[Item],
    targeted: Sequence[tuple[Item, MeasureData]],
    ctx: RenderContext,
) -> str | None:
    facts: list[str] = []
    shown = [(i, m) for i, m in targeted if _results(items, i)][:MAX_RECAP_MEASURES]
    for item, m in shown:
        if text := _measure_recap(m, _results(items, item), len(shown) > 1):
            facts.append(text)
    tasks = [i.data for i in items if isinstance(i.data, TaskData)]
    if tasks:
        done = sum(1 for t in tasks if t.done)
        facts.append(f"{done} of {len(tasks)} {'task' if len(tasks) == 1 else 'tasks'} done")
    if money := _money_recap(space, items, ctx):
        facts.append(money)
    if not facts:
        return None
    text = "; ".join(facts[:MAX_RECAP_FACTS])
    return text[:1].upper() + text[1:] + "."


def _asked(space: Space, items: Sequence[Item], ctx: RenderContext) -> bool:
    """Whether "How did it go?" is still open: no note was created on or after the goal date."""
    goal = space.goal_date
    return goal is not None and not any(
        isinstance(i.data, NoteData) and i.created_at.astimezone(ctx.zone).date() >= goal
        for i in items
    )


def _finish(
    space: Space,
    items: Sequence[Item],
    targeted: Sequence[tuple[Item, MeasureData]],
    ctx: RenderContext,
    hidden: bool,
) -> Finish | None:
    today, goal = ctx.today, space.goal_date
    judged = [(i, m, _results(items, i)) for i, m in targeted if _direction(m) is not None]
    if judged and all(_met(m, standing(m, rs)) and rs for _, m, rs in judged):
        days = [_first_met(m, rs) for _, m, rs in judged]
        reached_on = max(d for d in days if d is not None)
        title = _early(goal, reached_on, today, len(judged))
        return Finish("reached", title, None, False, str(judged[0][0].id))
    if goal is not None and goal < today:
        recap = None if hidden else _recap(space, items, targeted, ctx)
        return Finish("passed", PASSED_TITLE, recap, _asked(space, items, ctx), None)
    return None


# --- the whole -------------------------------------------------------------------------------


def progress(
    space: Space, items: Sequence[Item], ctx: RenderContext, *, numbers_hidden: bool = False
) -> Progress:
    """The pace sentence and the finish of ``space`` as of ``ctx.today``. ``numbers_hidden``: the
    user is in numbers-free mode, which hides both from a space that tracks the body."""
    if space.status is not SpaceStatus.ACTIVE:
        return NOTHING
    hidden = numbers_hidden and space.tracks_body
    targeted = _targeted(space, items)
    finish = _finish(space, items, targeted, ctx, hidden)
    pace: str | None = None
    if (
        finish is None
        and not hidden
        and space.goal_date is not None
        and space.goal_date > ctx.today
    ):
        for item, m in targeted:
            results = _results(items, item)
            if _direction(m) is None or (results and _met(m, standing(m, results))):
                continue
            pace = _pace_for(m, results, space, ctx.today)  # the first one decides, even if silent
            if pace and sum(_direction(t) is not None for _, t in targeted) > 1:
                pace = f"{m.label}: {pace[:1].lower()}{pace[1:]}"  # say which target it means
            break
    return Progress(pace, finish)
