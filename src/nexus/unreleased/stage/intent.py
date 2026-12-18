"""Reading the user's words without a model: what they want, which anchors they mean.

Used twice. The brain's lock-on step uses it to pulse the right anchors and play a cached
filler line within ~200 ms, before any model call. The fallback router uses it to run the demo
with no model at all. Everything here is pure text work (plus the one selected anchor the caller
looks up), so it is fast and testable.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from nexus.unreleased.stage.builders import find_area
from nexus.unreleased.stage.fixtures import AREAS_BY_ID
from nexus.unreleased.stage.ops import DEFAULT_SAVE_TITLE, parse_ref
from nexus.unreleased.stage.schemas import StageSummary, TemplateId, VoiceAnchor

IntentKind = Literal["research", "compare", "open", "plan", "edit", "save", "point"]
FastKind = Literal["undo", "back", "show_day", "recent", "save", "trips", "open_trip"]

# Pointing at a stop ("point") has no filler: the highlight is the answer.
FILLERS: dict[IntentKind, str] = {
    "research": "Pulling up Kyoto now.",
    "compare": "Comparing those two.",
    "open": "Opening it.",
    "plan": "Sketching Day 1.",
    "edit": "Recalculating.",
    "save": "Saving your draft.",
}

MAX_SPOKEN_WORDS = 45
MAX_SPOKEN_SENTENCES = 2

_NUM = r"(?:\d{1,2}|one|two|three|four|five|six|first|second|third|fourth|fifth|sixth)"
_HASH_RE = re.compile(r"#\s*(\d{1,2})\b")
_NUMBERED_RE = re.compile(rf"\b(?:number|no\.?|option|item|area|stop)\s*({_NUM})\b")
_ORDINAL_STOP_RE = re.compile(
    r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last)"
    r"\s+(?:stop|one|place|item|slot|spot)\b"
)
_MEAL_RE = re.compile(r"\b(lunch|dinner|breakfast|brunch)\b")
_WORD_RE = re.compile(r"[a-z0-9]+")
# Words that can follow a verb in an edit or a question without naming a stop.
_NOT_A_STOP_NAME = {
    "move", "show", "open", "remove", "delete", "drop", "swap", "push", "shift", "tell", "what",
    "when", "where", "this", "that", "stop", "stops", "place", "after", "before", "about", "from",
    "with", "into", "have", "does", "time", "next", "last", "first", "second", "third", "fourth",
    "day", "days", "undo", "save", "okay", "please", "again", "there", "here", "than", "then",
}  # fmt: skip
_PAIR_RE = re.compile(
    rf"\b({_NUM})\s*(?:and|&|,|with|versus|vs\.?|to)\s*(?:number\s*|#\s*)?({_NUM})\b"
)
_FIRST_N_RE = re.compile(r"\b(?:the\s+)?(?:first|top)\s+(two|three|four|2|3|4)\b")
_THIS_RE = re.compile(r"\b(?:this|that)\s+(?:one|area|place|stop|spot)\b|\bthis\b")

_SAVE_RE = re.compile(r"\bsave\b")
_EDIT_RE = re.compile(r"\b(?:move|add|remove|delete|drop|swap|push|shift)\b")
_COMPARE_RE = re.compile(r"\b(?:compare|comparing|versus|vs)\b")
_OPEN_RE = re.compile(r"\b(?:open|drill|dig into|tell me more|zoom in)\b")
_PLAN_RE = re.compile(
    r"\bsketch\b|\bitinerary\b|\block\b.*\bin\b|\bday\s*(?:1|one)\b|\brain\b"
    r"|\bplan (?:day|it out)\b"
)
_RESEARCH_RE = re.compile(r"\bkyoto\b|\bareas?\b|\bneighbou?rhoods?\b|\bplan\b|\btrip\b")

_BASE = r"base(?:\s?camp)?"
_PIN_RE = re.compile(
    r"\block(?:ed)?\b.*\bin\b|\bpin\b"
    rf"|\b(?:make|use|set|take|choose)\b.*\bas\b.*\b{_BASE}\b"
    rf"|\b(?:make|set)\b.*\b(?:the|our|my)\s+{_BASE}\b"
)
_PLAN_ASK_RE = re.compile(
    r"\bsketch\b|\bitinerary\b|\bplan\b|\bday\s*(?:1|one)\b|\bdays\b|\brain\b"
)

_UNDO_RE = re.compile(r"\bundo\b")
_BACK_RE = re.compile(r"\bgo back\b(?:\s+to)?(?P<what>.*)$", re.IGNORECASE)
_SHOW_DAY_RE = re.compile(
    rf"\b(?:show|go to|switch to|open|see|jump to|take me to)(?:\s+me)?\s+day\s*(?P<n>{_NUM})\b"
    rf"|\bwhat(?:'s|s| is)\s+on\s+day\s*(?P<m>{_NUM})\b"
    rf"|^\s*(?:on\s+)?day\s*(?P<k>{_NUM})\s*(?:please)?[\s.!?]*$",
    re.IGNORECASE,
)
_ASK = r"(?:(?:please|can you|could you)\s+)?"
_OPEN_VERBS = r"(?:open|show|pull up|bring up|go to|see|load|take me to|list)(?:\s+me)?"
_TRIPS_RE = re.compile(
    rf"^{_ASK}(?:{_OPEN_VERBS}\s+)?(?:(?:all\s+)?(?:of\s+)?(?:my|the)\s+)?(?:upcoming\s+)?trips"
    r"(?:\s+(?:please|now))?[\s.!?]*$"
    r"|^what trips do i have\b",
    re.IGNORECASE,
)
_OPEN_TRIP_RE = re.compile(
    rf"^{_ASK}{_OPEN_VERBS}\s+(?:my|the)\s+(?P<dest>.+?)\s+(?:trip|itinerary)"
    r"(?:\s+(?:please|now))?[\s.!?]*$",
    re.IGNORECASE,
)
_OPEN_TRIP_TO_RE = re.compile(
    rf"^{_ASK}{_OPEN_VERBS}\s+(?:my|the)\s+(?:trip|itinerary)\s+(?:to|for|in)\s+(?P<dest>.+?)"
    r"[\s.!?]*$",
    re.IGNORECASE,
)
_OPEN_TRIP_N_RE = re.compile(
    rf"^{_ASK}{_OPEN_VERBS}\s+(?:my\s+)?trip\s+(?:number\s+|no\.?\s*|#\s*)?(?P<dest>{_NUM})"
    r"[\s.!?]*$",
    re.IGNORECASE,
)
_RECENT_RE = re.compile(
    r"\b(?:show|open|see)(?:\s+me)?(?:\s+(?:my|the|all))?\s+recent(?:\s+screens?)?\b", re.IGNORECASE
)
_SAVE_AS_RE = re.compile(
    r"\bsave\b(?:\s+(?:this|it|that|the draft|my draft|the plan))?\s+as\s+(?P<title>.+)$",
    re.IGNORECASE,
)
_ARTICLES_RE = re.compile(r"^(?:(?:my|the|a|an|our)\s+)+", re.IGNORECASE)
_ALL_LOWER_PROPER = {
    "kyoto",
    "japan",
    "okazaki",
    "higashiyama",
    "arashiyama",
    "nakagyo",
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
}


@dataclass(frozen=True)
class Intent:
    kind: IntentKind
    refs: list[str]
    pill: str
    filler: str
    only_pointing: bool = False  # nothing but a reference to stops: the highlight is the answer


@dataclass(frozen=True)
class PinIntent:
    """ "Lock Okazaki in and sketch Day 1 with a rain backup": pin, and maybe plan too."""

    area: str | None  # the area named in the utterance, if any
    plan: bool
    rain_backup: bool


@dataclass(frozen=True)
class FastPath:
    kind: FastKind
    arg: str | None = None


def detect_kind(text: str, active_template: TemplateId | None) -> IntentKind | None:
    """What the user wants, by keyword; None when it is not clear (or a fast path)."""
    t = text.casefold()
    if _SAVE_RE.search(t):
        return "save"
    if active_template == "itinerary_timeline" and _EDIT_RE.search(t):
        return "edit"
    if _COMPARE_RE.search(t):
        return "compare"
    if _OPEN_RE.search(t):
        return "open"
    if _PLAN_RE.search(t):
        return "plan"
    if _RESEARCH_RE.search(t):
        return "research"
    return None


def find_refs(
    text: str,
    anchors: list[VoiceAnchor],
    selected: VoiceAnchor | None,
    meals: Sequence[VoiceAnchor] = (),
) -> list[str]:
    """Anchor refs the utterance points at, in the order spoken.

    Understands "#1", "number two", "one and two", "the first two", "the second stop", "the
    last one", an anchor's label on the screen, a stop named by part of its name ("Kiyomizu"),
    a meal word ("lunch", resolved among ``meals``, the open day's meal stops) and "this one"
    (the selected anchor). Refs that are not on the screen are dropped.
    """
    t = text.casefold()
    present = {a.ref for a in anchors}
    found: list[tuple[float, str]] = []

    def add(pos: float, number: int | None) -> None:
        if number is not None and f"#{number}" in present:
            found.append((pos, f"#{number}"))

    for m in _HASH_RE.finditer(t):
        add(m.start(), int(m.group(1)))
    for m in _NUMBERED_RE.finditer(t):
        add(m.start(), parse_ref(m.group(1)))
    for m in _PAIR_RE.finditer(t):
        add(m.start(1), parse_ref(m.group(1)))
        add(m.start(2), parse_ref(m.group(2)))
    for m in _FIRST_N_RE.finditer(t):
        count = parse_ref(m.group(1)) or 0
        for n in range(1, count + 1):
            add(m.start() + n * 0.01, n)
    for m in _ORDINAL_STOP_RE.finditer(t):
        if m.group(1) == "last":
            if anchors:
                found.append((m.start(), anchors[-1].ref))
        else:
            add(m.start(), parse_ref(m.group(1)))
    for anchor in anchors:
        label = anchor.label.casefold()
        pos = t.find(label) if len(label) >= 3 else -1
        if pos >= 0:
            found.append((pos, anchor.ref))
    if not found:
        found += _named_stops(t, anchors) + _meal_refs(t, meals)
    if not found:
        slug = find_area(text)
        if slug is not None:
            name = AREAS_BY_ID[slug].name.casefold()
            found += [(0, a.ref) for a in anchors if a.label.casefold() == name]
    if selected is not None and _THIS_RE.search(t):
        found.append((t.find("this") if "this" in t else t.find("that"), selected.ref))

    refs: list[str] = []
    for _, ref in sorted(found, key=lambda item: item[0]):
        if ref not in refs:
            refs.append(ref)
    return refs


def _named_stops(t: str, anchors: list[VoiceAnchor]) -> list[tuple[float, str]]:
    """Stops whose name has a word the utterance uses ("Kiyomizu" for "Kiyomizu-dera"),
    when exactly one stop does."""
    found: list[tuple[float, str]] = []
    for m in _WORD_RE.finditer(t):
        word = m.group()
        if len(word) < 4 or word in _NOT_A_STOP_NAME:
            continue
        hits = [
            a.ref
            for a in anchors
            if a.entity_type == "slot" and word in _WORD_RE.findall(a.label.casefold())
        ]
        if len(hits) == 1:
            found.append((m.start(), hits[0]))
    return found


def _meal_refs(t: str, meals: Sequence[VoiceAnchor]) -> list[tuple[float, str]]:
    """The meal stop a meal word means: one named for it, else the day's first meal."""
    meal = _MEAL_RE.search(t)
    if meal is None or not meals:
        return []
    named = next((a for a in meals if meal.group(1) in a.label.casefold()), meals[0])
    return [(meal.start(), named.ref)]


_FILLER_WORDS = {
    "what", "whats", "what's", "is", "are", "where", "wheres", "where's", "show", "me", "which",
    "the", "that", "this", "one", "please", "and", "it", "a", "stop", "stops", "s",
}  # fmt: skip


def _only_pointing(text: str, anchors: list[VoiceAnchor], meals: Sequence[VoiceAnchor]) -> bool:
    """Whether, once the words that point at stops are taken out ("#2", "the second stop",
    "stop 3", a stop's name or a word of it, "lunch"), only question and filler words are
    left. "What's the second stop?" is; "drop the second stop" or "move it to 3pm" is not."""
    t = text.casefold().replace("\u2019", "'")
    for pattern in (_HASH_RE, _NUMBERED_RE, _ORDINAL_STOP_RE, _MEAL_RE):
        t = pattern.sub(" ", t)
    slot_words = {
        w
        for a in [*anchors, *meals]
        if a.entity_type == "slot"
        for w in _WORD_RE.findall(a.label.casefold())
    }
    labels = sorted((a.label.casefold() for a in anchors if a.entity_type == "slot"), key=len)
    for label in reversed(labels):
        t = t.replace(label, " ")
    words = re.findall(r"[a-z0-9']+", t)
    return all(w in _FILLER_WORDS or (len(w) >= 4 and w in slot_words) for w in words)


def lock_on(
    text: str,
    active_template: TemplateId | None,
    anchors: list[VoiceAnchor],
    selected: VoiceAnchor | None,
    meals: Sequence[VoiceAnchor] = (),
) -> Intent | None:
    """The intent, the anchors to pulse and a pill naming it; None when nothing is clear.

    On an itinerary, words that only point at stops ("what's the second stop", "lunch") are an
    intent of their own: the stops light up and no model call is needed to do that.
    """
    kind = detect_kind(text, active_template)
    refs = find_refs(text, anchors, selected, meals)
    if kind is None:
        if active_template != "itinerary_timeline" or not refs:
            return None
        labels = {a.ref: a.label for a in anchors}
        pill = "Looking at " + ", ".join(labels.get(r, r) for r in refs[:2]) + "…"
        pure = _only_pointing(text, anchors, meals)
        return Intent(kind="point", refs=refs, pill=pill, filler="", only_pointing=pure)
    labels = {a.ref: a.label for a in anchors}
    pill = _pill(kind, refs, labels)
    return Intent(kind=kind, refs=refs, pill=pill, filler=FILLERS[kind])


def _pill(kind: IntentKind, refs: list[str], labels: dict[str, str]) -> str:
    if kind == "compare":
        if len(refs) >= 2:
            return "Comparing " + ", ".join(refs[:-1]) + f" and {refs[-1]}…"
        return "Comparing…"
    if kind == "open":
        return f"Opening {labels[refs[0]]}…" if refs else "Opening…"
    if kind == "plan":
        return "Sketching Day 1…"
    if kind == "research":
        return "Pulling up Kyoto…"
    if kind == "edit":
        return "Recalculating transit…"
    return "Preparing your draft…"


def parse_fast(text: str) -> FastPath | None:
    """The utterances that need no model: undo, go back, show day N, recent screens, save as,
    and the user's own trips (list them, open one)."""
    stripped = text.strip()
    save = _SAVE_AS_RE.search(stripped)
    if save is not None:
        return FastPath("save", save.group("title"))
    if _UNDO_RE.search(stripped.casefold()) and len(stripped.split()) <= 5:
        return FastPath("undo")
    back = _BACK_RE.search(stripped)
    if back is not None:
        return FastPath("back", back.group("what").strip(" .!?,"))
    day = _SHOW_DAY_RE.search(stripped)
    if day is not None:
        number = parse_ref((day.group("n") or day.group("m") or day.group("k")).casefold())
        if number is not None:
            return FastPath("show_day", str(number))
    trip = parse_trip(stripped)
    if trip is not None:
        return trip
    if _RECENT_RE.search(stripped):
        return FastPath("recent")
    return None


def parse_trip(text: str) -> FastPath | None:
    """ "show my trips" lists them; "open my Tokyo trip", "show my Tokyo itinerary", "open my
    trip to Tokyo" or "open trip 2" opens one. Anything else is not about the user's trips."""
    if _TRIPS_RE.search(text) is not None:
        return FastPath("trips")
    for pattern in (_OPEN_TRIP_RE, _OPEN_TRIP_TO_RE, _OPEN_TRIP_N_RE):
        found = pattern.search(text)
        if found is not None:
            return FastPath("open_trip", found.group("dest").strip())
    return None


def parse_pin(text: str) -> PinIntent | None:
    """A request to pin the basecamp ("lock it in", "pin Okazaki", "use this as base")."""
    t = text.casefold()
    if _SAVE_RE.search(t) or _PIN_RE.search(t) is None:
        return None
    return PinIntent(
        area=find_area(text),
        plan=_PLAN_ASK_RE.search(t) is not None,
        rain_backup="rain" in t,
    )


def normalise_title(raw: str, default: str = DEFAULT_SAVE_TITLE) -> str:
    """ "my kyoto march draft." -> "Kyoto March draft": no article, no stray punctuation."""
    title = _ARTICLES_RE.sub("", " ".join(raw.split()).strip(" .!?,\"'“”"))
    if not title:
        return default
    if title == title.lower():
        words = [w.capitalize() if w in _ALL_LOWER_PROPER else w for w in title.split()]
        title = " ".join(words)
    return title[0].upper() + title[1:]


def find_recent(
    recent: list[StageSummary], query: str, exclude_id: str | None
) -> StageSummary | None:
    """The most recent screen (not ``exclude_id``) that ``query`` names by kind or crumb.

    An empty query means "the previous screen".
    """
    q = _ARTICLES_RE.sub("", query.casefold().strip())
    q = re.sub(r"\b(?:screen|one|page|view)\b", "", q).strip()
    candidates = sorted(
        (s for s in recent if s.screen_id != exclude_id), key=lambda s: s.created_at, reverse=True
    )
    if not q:
        return candidates[0] if candidates else None
    template: TemplateId | None = None
    if re.search(r"compar", q):
        template = "side_by_side_comparison"
    elif re.search(r"mood|areas|neighbo|options|research|first", q):
        template = "visual_moodboard"
    elif re.search(r"itinerar|plan|day|schedule|timeline", q):
        template = "itinerary_timeline"
    elif re.search(r"reader|deep|detail|notes", q):
        template = "deep_dive_reader"
    for summary in candidates:
        if template is not None:
            if summary.template == template:
                return summary
        elif q in summary.crumb.casefold() or q in summary.title.casefold():
            return summary
    return None


def trim_spoken(text: str) -> str:
    """Spoken-reply limits: no markdown or lists, at most 2 sentences and 45 words."""
    cleaned = re.sub(r"[`*_#>]+", "", text)
    cleaned = re.sub(r"(?m)^\s*(?:[-•]|\d+[.)])\s+", "", cleaned)
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        return ""
    sentences = _sentences(cleaned)[:MAX_SPOKEN_SENTENCES]
    words = " ".join(sentences).split()
    if len(words) <= MAX_SPOKEN_WORDS:
        return " ".join(words)
    first = sentences[0].split()
    if len(first) <= MAX_SPOKEN_WORDS and len(sentences) > 1:
        return " ".join(first)
    return " ".join(words[:MAX_SPOKEN_WORDS]).rstrip(",;:-—") + "."


_NO_BREAK = ("a.m.", "p.m.", "st.", "vs.", "no.", "min.", "approx.", "e.g.", "i.e.")


def _sentences(text: str) -> list[str]:
    sentences: list[str] = []
    for part in re.split(r"(?<=[.!?])\s+", text):
        if sentences and sentences[-1].casefold().endswith(_NO_BREAK):
            sentences[-1] += " " + part
        else:
            sentences.append(part)
    return sentences


_SCREEN_NAMES: dict[TemplateId, str] = {
    "side_by_side_comparison": "the comparison",
    "visual_moodboard": "the moodboard",
    "itinerary_timeline": "your itinerary",
}


def screen_name(summary: StageSummary) -> str:
    """How to say a screen aloud: "the comparison", "your itinerary", or its crumb."""
    return _SCREEN_NAMES.get(summary.template, summary.crumb)
