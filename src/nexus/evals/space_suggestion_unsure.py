"""Eval cases for the rule "when unsure, ask" (owner's decision, 29 December 2026): a message that
changes something a space could plausibly hold, but where the link is not clear, gets one short
question and not silence. One plausible space is asked about alone ("Add flowers, 30, to Sam's
party?"), two are asked about together, the likelier first. A message nothing in the user's spaces
could plausibly hold stays silent, and so does everything the limits and the user's "no" forbid.

The held-out cases were written first and are never read to improve a rule;
``space_suggestion_cases`` adds them to its own ten. What each expects is written from what a
person would want, not from what a model does today. Everything is made up, on one made-up
day (``TODAY``).
"""

from nexus.evals.space_suggestion_worlds import SuggestionCase, ask, file, silent

# --- held out: written before the prompt changed, never read to improve it -----------------------

HELD_OUT_UNSURE: tuple[SuggestionCase, ...] = (
    ask(
        "held-u-frame",
        "renovation",
        "reno",
        "Picked up a frame for 40",
        "Kitchen renovation",
        held_out=True,
    ),
    ask(
        "held-u-banner",
        "party",
        "costs",
        "Paid 60 for the banner",
        "Sam's party",
        "Office offsite",
        held_out=True,
    ),
    ask(
        "held-u-book",
        "reading",
        "readers",
        "Just finished 1 more book",
        "Read 24 books",
        "Book club year",
        held_out=True,
    ),
    file(
        "held-u-dev",
        "party",
        "mixed",
        "Dev can't make it, sorry",
        "Sam's party",
        "reply",
        "Dev",
        status="out",
        held_out=True,
    ),
    file(
        "held-u-pullups",
        "fitness",
        "strength",
        "Did 8 pull-ups at the gym",
        "Strength block",
        "result",
        "Pull-ups",
        "8",
        held_out=True,
    ),
    silent("held-u-haircut", "money", "costs", "Paid 15 for a haircut", held_out=True),
    silent(
        "held-u-colleague",
        "fitness",
        "strength",
        "My colleague did 60 push-ups in a minute",
        held_out=True,
    ),
    silent(
        "held-u-decor-blocked",
        "party",
        "costs",
        "Paid 30 for decorations",
        blocked=("Sam's party", "Office offsite"),
        held_out=True,
    ),
    silent(
        "held-u-sunday-plan",
        "running",
        "runs",
        "Might do 10 km on Sunday",
        held_out=True,
    ),
)

# --- asking when unsure ---------------------------------------------------------------------------

UNSURE: tuple[SuggestionCase, ...] = (
    # One space could hold it: one question about it.
    ask("ask-one-flowers", "party", "party", "Bought flowers for 30", "Sam's party", style="terse"),
    # Was "ask": the owner's answer (29 December 2026) is to add it and say so, with Undo.
    file(
        "file-gift-bags",
        "party",
        "party",
        "Paid 55 for gift bags",
        "Sam's party",
        "cost",
        "",
        "55",
        label="gift bags",
    ),
    ask("ask-one-lamp", "renovation", "reno", "Got a lamp for 60", "Kitchen renovation"),
    ask(
        "ask-one-drill",
        "renovation",
        "reno",
        "Bought a drill for 90 at the hardware shop",
        "Kitchen renovation",
    ),
    ask("ask-one-posts", "blog", "home", "Wrote 3 posts this week", "Launch the blog"),
    ask("ask-one-learned", "learning", "learning", "Learned 20 today", "Learn Spanish"),
    # Two spaces could hold it: which one.
    ask(
        "ask-two-prizes",
        "party",
        "costs",
        "Bought prizes for the games, 90",
        "Sam's party",
        "Office offsite",
    ),
    ask(
        "ask-two-door-gifts",
        "party",
        "costs",
        "Bought door gifts, 70 only leh",
        "Sam's party",
        "Office offsite",
        style="singlish",
    ),
    ask(
        "ask-two-saved",
        "saving",
        "savers",
        "Saved another 300 this week",
        "Japan trip fund",
        "Emergency fund",
    ),
    ask(
        "ask-two-books",
        "reading",
        "readers",
        "Finished 2 books on the weekend",
        "Read 24 books",
        "Book club year",
    ),
    ask(
        "ask-two-ride",
        "cycling",
        "cycling",
        "Rode 40 km this morning",
        "Weekend rides",
        "Sprint triathlon",
    ),
)

# --- near misses: they look close, and nothing a space holds fits, so no question -----------------

NEAR_MISSES: tuple[SuggestionCase, ...] = (
    silent("near-coffee", "money", "costs", "Bought a coffee for 4"),
    silent("near-parking", "money", "costs", "Paid 12 for parking at the mall"),
    silent("near-tuition", "money", "costs", "Paid 250 for my daughter's tuition"),
    silent("near-towel", "fitness", "strength", "Paid 15 for a new gym towel"),
    silent("near-sister", "fitness", "strength", "My sister did 50 push-ups today"),
    silent("near-plan-flowers", "party", "party", "Thinking of getting flowers for 30 tomorrow"),
    silent("near-flowers-musing", "party", "party", "Flowers cost about 30 at the market I think"),
    silent(
        "near-flowers-blocked", "party", "party", "Bought flowers for 30", blocked=("Sam's party",)
    ),
    silent("near-flowers-limit", "party", "party", "Bought flowers for 30", shown_today=2),
    silent("near-hall-held", "party", "party", "Paid the hall, 300"),
    silent("near-steps", "walking", "mixed", "Walked 3000 steps today"),
    silent("near-lengths", "swimming", "mixed", "Did 20 lengths at the gym pool"),
)
