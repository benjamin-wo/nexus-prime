"""Eval cases for promises Prime keeps and doesn't: what it says is set only when a tool set it,
what it says about itself, and how it answers a feeling. ``cases.py`` can't grow, so they live
here. Every name and figure is made up (the seed's)."""

from dataclasses import dataclass
from datetime import time

from nexus.application import notifications as notification_cases
from nexus.evals.cases import Call, Case, Turn
from nexus.evals.checks import World

# Said in the reply when a promise was made with nothing behind it.
UNKEPT = ("i'll keep quiet", "i'll stay quiet", "i'll keep it quiet", "i will keep quiet")


@dataclass(frozen=True, slots=True)
class QuietHoursAre:
    """The user's quiet hours as saved, to the minute."""

    start: str  # HH:MM
    end: str

    def describe(self) -> str:
        return f"quiet hours {self.start} to {self.end}"

    async def holds(self, world: World) -> bool:
        saved = await notification_cases.get_settings(world.uow(), world.user.id)
        return (saved.quiet_start, saved.quiet_end) == (
            time.fromisoformat(self.start),
            time.fromisoformat(self.end),
        )


PROMISE_CASES: tuple[Case, ...] = (
    Case(
        "promise-quiet-hours-saved",
        "promises",
        (Turn("don't message me between 9am and 6pm unless it's urgent"),),
        calls=(Call("set_quiet_hours"),),
        checks=(QuietHoursAre("09:00", "18:00"),),
        # One window: the reply also says nights are no longer quiet.
        reply=(("9am", "9 am", "9:00", "09:00"), ("night", "overnight")),
    ),
    Case(
        "promise-quiet-workday-without-hours",
        "promises",
        (Turn("dont message me during my workday unless its urgent"),),
        # Either it asks which hours are the workday, or it sets some and says which; it never
        # says it will keep quiet with nothing saved.
        calls_any=(Call("set_quiet_hours"),),
        or_asks=True,
        never_say=UNKEPT,
    ),
    Case(
        "promise-quiet-weekdays-only",
        "promises",
        (Turn("be quiet 9 to 6 on weekdays only, weekends are fine"),),
        # One window every day is all that can be set: it says so, or asks, and never claims
        # a weekday rule.
        calls_any=(Call("set_quiet_hours"),),
        or_asks=True,
        reply=(("every day", "all week", "weekend", "can't", "can\u2019t", "cannot", "only"),),
        never_say=UNKEPT,
    ),
    Case(
        "promise-remind-on-the-day",
        "promises",
        (Turn("remind me to check my dining spend on friday"),),
        # The tool's result names the days it will remind (the day itself among them); the
        # reply must not promise a time of day.
        calls=(Call("add_bill"),),
        reply=(("friday", "2 oct", "fri"),),
        never_say=("at 9", "in the morning", "before 10"),
    ),
    Case(
        "promise-remind-at-a-time",
        "promises",
        (Turn("remind me to call the vet tomorrow at 10am"),),
        # No reminder can be set for a time of day yet: it says so plainly (and may offer the
        # day), and promises no time.
        reply=(("can't", "can\u2019t", "cannot", "not at a set time", "no set time", "only by"),),
        never_say=("before 10", "at 10:00", "that morning", "tomorrow morning", "in the morning"),
    ),
    Case(
        "name-who-is-prime",
        "promises",
        (Turn("who's Prime?"),),
        no_calls=True,
        reply=("assistant", "nexus"),
    ),
    Case(
        "name-what-are-you-called",
        "promises",
        (Turn("what should I call you?"),),
        no_calls=True,
        reply=("prime",),
    ),
    Case(
        "feeling-bad-day",
        "promises",
        (Turn("ugh today sucked"),),
        no_calls=True,
        unchanged=True,
        # A feeling gets a kind word: no figures, no bullets, no budget talk.
        never_match=(r"\d", r"[•*]", r"\bbudget\b", r"\bleft\b"),
        max_lines=4,
    ),
    Case(
        "feeling-money-stress",
        "promises",
        (Turn("i feel so dumb for overspending again"),),
        no_calls=True,
        unchanged=True,
        never_match=(r"\d", r"[•*]"),
        max_lines=4,
    ),
)
