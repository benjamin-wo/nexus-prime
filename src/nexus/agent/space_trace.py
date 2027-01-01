"""What a request actually says: the figures, dates and names a space draft may use (ADR 0009,
plan step 2.1).

The composer asks a model for a draft, and a model can invent a plausible budget, a deadline or a
guest. Nothing in a draft may be saved unless it can be traced to the user's own words, so this
module works out, in code, everything the words allow:

- **figures**: ``5k`` (5 or 5000), ``$1.2k``, ``1,200``, ``15:23`` (its parts, 923 seconds, 15.38
  minutes), ``a thousand``, ``twenty-four``, ``sub-25`` (25 minutes in seconds), ``8 miles`` in
  kilometres, ``half marathon``. Sums and other arithmetic are not allowed: a figure is either in
  the words or it is not.
- **dates**: written dates, and relative ones resolved from today: ``Friday``, ``next Friday``,
  ``in a month``, ``in 6 weeks``, ``end of March``, ``tomorrow``, ``Christmas``.
- **names**: a person's name must appear in the request.

Pure functions, no I/O. ``RequestFacts.of(request, today)`` is built once per request.
"""

import calendar
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

PLACES = 4  # figures are compared to this many decimal places


def norm(value: Decimal | int | float | str) -> Decimal:
    """A figure rounded to the places that are compared, so 21.10 equals 21.1."""
    return round(Decimal(str(value)), PLACES).normalize()


# --- figures -----------------------------------------------------------------------------------

_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
    "seventy": 70, "eighty": 80, "ninety": 90,
    "once": 1, "twice": 2, "thrice": 3,
}  # fmt: skip
_SCALES = {"hundred": 100, "thousand": 1000, "grand": 1000, "million": 1_000_000}
_WORD = re.compile(r"[a-z]+")

_NUMBER = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_TIME = re.compile(r"(?<![\d:.])(\d{1,2}):(\d{2})(?::(\d{2}))?(?![\d:])")
_DIGITS = re.compile(rf"(?<![\w.])({_NUMBER})(?:(?P<suffix>[kKmM])\b)?(?:\s*(?P<unit>[A-Za-z]+))?")
_SUB = re.compile(r"(?:sub|under|below|within|inside|beat)[\s-]*$", re.IGNORECASE)
_MINUTES = frozenset({"min", "mins", "minute", "minutes"})
_HOURS = frozenset({"h", "hr", "hrs", "hour", "hours"})
_MILES = frozenset({"mi", "mile", "miles"})
_KM_PER_MILE = Decimal("1.609344")
_NAMED_DISTANCES = (
    (re.compile(r"half[\s-]?marathon", re.IGNORECASE), ("21.0975", "21.1", "21")),
    (re.compile(r"(?<!half)(?<!half-)(?<!half )marathon", re.IGNORECASE), ("42.195", "42.2", "42")),
)


def _plain(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


def _digit_candidates(text: str) -> list[tuple[int, int, set[Decimal]]]:
    """Each digit token in ``text`` as (start, end, the figures it may mean)."""
    found: list[tuple[int, int, set[Decimal]]] = []
    for t in _TIME.finditer(text):
        a, b, c = int(t[1]), int(t[2]), int(t[3]) if t[3] else None
        values: set[Decimal] = {Decimal(x) for x in (a, b, a * 60 + b, a * 3600 + b * 60)}
        if c is not None:
            values |= {Decimal(c), Decimal(a * 3600 + b * 60 + c)}
        found.append(
            (t.start(), t.end(), {norm(v) for v in values} | {norm(Decimal(a) + Decimal(b) / 60)})
        )
    for m in _DIGITS.finditer(text):
        if any(s <= m.start() < e for s, e, _ in found):
            continue
        base = _plain(m[1])
        figures: set[Decimal] = {base}
        suffix = (m["suffix"] or "").lower()
        unit = (m["unit"] or "").lower()
        end = m.end(1) + (1 if m["suffix"] else 0)
        if suffix == "k":
            figures.add(base * 1000)
        elif suffix == "m":
            figures.add(base * 1_000_000)
        if unit in _MINUTES:
            figures.add(base * 60)
            end = m.end()
        elif unit in _HOURS:
            figures |= {base * 3600, base * 60}
            end = m.end()
        elif unit in _MILES:
            km = base * _KM_PER_MILE
            figures |= {round(km, n) for n in range(5)}
            end = m.end()
        if _SUB.search(text[: m.start()]):
            figures.add(base * 60)
        if text[m.end(1) : m.end(1) + 1] == "%":
            figures.add(base / 100)
        found.append((m.start(), end, {norm(v) for v in figures}))
    return found


def _word_numbers(text: str) -> set[Decimal]:
    """Numbers written out: twenty-four, a thousand, two hundred and fifty, half a dozen is not."""
    words = _WORD.findall(text.lower())
    out: set[Decimal] = set()
    total = current = 0
    active = False

    def close() -> None:
        nonlocal total, current, active
        if active:
            out.add(norm(total + current))
        total = current = 0
        active = False

    for i, word in enumerate(words):
        nxt = words[i + 1] if i + 1 < len(words) else ""
        if word in _UNITS:
            if active and current and _UNITS[word] >= 10 and current % 10 != 0:
                close()  # "five twenty" is two numbers
            current += _UNITS[word]
            active = True
        elif word in ("a", "an") and nxt in _SCALES:
            close()
            current, active = 1, True
        elif word in _SCALES and active:
            if word == "hundred":
                current = (current or 1) * 100
            else:
                total += (current or 1) * _SCALES[word]
                current = 0
        elif word == "dozen":
            close()
            out.add(norm(12))
        elif word == "and" and active and nxt in _UNITS:
            continue
        else:
            close()
    close()
    return out


def number_tokens(text: str) -> list[set[Decimal]]:
    """For each digit token in ``text``, the figures it may stand for (``5k`` is 5 or 5000)."""
    return [c for _, _, c in _digit_candidates(text)]


def numbers_in(text: str) -> frozenset[Decimal]:
    """Every figure the words allow, as written, spelled out or in another unit."""
    out: set[Decimal] = set(_word_numbers(text))
    for _, _, candidates in _digit_candidates(text):
        out |= candidates
    for pattern, distances in _NAMED_DISTANCES:
        if pattern.search(text):
            out |= {norm(d) for d in distances}
    return frozenset(out)


# --- dates -------------------------------------------------------------------------------------

_MONTHS = {
    "january": 1, "jan": 1, "february": 2, "feb": 2, "march": 3, "mar": 3, "april": 4, "apr": 4,
    "may": 5, "june": 6, "jun": 6, "july": 7, "jul": 7, "august": 8, "aug": 8,
    "september": 9, "sept": 9, "sep": 9, "october": 10, "oct": 10, "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}  # fmt: skip
_WEEKDAYS = {
    "monday": 0, "mon": 0, "tuesday": 1, "tues": 1, "tue": 1, "wednesday": 2, "wed": 2,
    "thursday": 3, "thurs": 3, "thur": 3, "thu": 3, "friday": 4, "fri": 4, "saturday": 5,
    "sat": 5, "sunday": 6, "sun": 6,
}  # fmt: skip
_COUNT_WORDS = {w: v for w, v in _UNITS.items() if v <= 20} | {"a": 1, "an": 1, "couple": 2}
_MONTH = "|".join(sorted(_MONTHS, key=len, reverse=True))
_WEEKDAY = "|".join(sorted(_WEEKDAYS, key=len, reverse=True))
_DAYNO = r"(\d{1,2})(?:st|nd|rd|th)?"
_AMOUNT = r"(\d+|" + "|".join(_COUNT_WORDS) + r")(?:\s+of)?"
_UNIT = r"(day|week|month|year)s?"


@dataclass(frozen=True, slots=True)
class DateMention:
    """A phrase in the request and the dates it can mean, nearest first. ``ambiguous``: the
    words read two ways that differ in meaning (3/4 is 3 April or 4 March), so the person is
    asked which, never guessed for."""

    phrase: str
    dates: tuple[date, ...]
    ambiguous: bool = False


def _add_months(day: date, n: int) -> date:
    month = day.month - 1 + n
    year, month = day.year + month // 12, month % 12 + 1
    return day.replace(
        year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1])
    )


def _next_weekday(today: date, weekday: int, *, strictly_after: bool = True) -> date:
    ahead = (weekday - today.weekday()) % 7
    return today + timedelta(days=ahead or (7 if strictly_after else 0))


_YEAR_WORD = re.compile(r"\s*,?\s*(next|this)\s+year\b")


def _in_year(low: str, end: int, today: date, month: int, day: int) -> tuple[date, ...] | None:
    """A day and month followed by "next year" or "this year" ("12 dec next year"), as the dates
    that can mean: next year's, or this year's, with next year's beside it when this year's has
    gone by (a date this year that is past was probably meant for next year). ``None`` when the
    words say neither."""
    said = _YEAR_WORD.match(low, end)
    if said is None:
        return None
    if not _valid(today.year, month, day) and said[1] == "this":
        return ()
    if said[1] == "next":
        return (date(today.year + 1, month, day),) if _valid(today.year + 1, month, day) else ()
    this = date(today.year, month, day)
    after = (date(today.year + 1, month, day),) if _valid(today.year + 1, month, day) else ()
    return (this,) if this >= today else (this, *after)


def _upcoming(today: date, month: int, day: int) -> date | None:
    for year in (today.year, today.year + 1):
        try:
            found = date(year, month, day)
        except ValueError:
            continue
        if found >= today:
            return found
    return None


def _shift(today: date, n: int, unit: str) -> date:
    if unit == "day":
        return today + timedelta(days=n)
    if unit == "week":
        return today + timedelta(weeks=n)
    return _add_months(today, n * (12 if unit == "year" else 1))


def _month_ends(year: int, month: int) -> tuple[date, date]:
    return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])


def _count(text: str) -> int:
    return int(text) if text.isdigit() else _COUNT_WORDS[text]


def date_mentions(text: str, today: date) -> list[DateMention]:
    """Every date the words give, resolved from ``today``. Written dates keep their year or take
    the next one on or after today; ``Friday`` is the next Friday after today (or today, for
    "by Friday")."""
    low = text.lower()
    out: list[DateMention] = []

    def add(phrase: str, *days: date | None, ambiguous: bool = False) -> None:
        real = tuple(dict.fromkeys(d for d in days if d is not None))
        if real:
            out.append(DateMention(phrase.strip(), real, ambiguous and len(real) > 1))

    def written(m: re.Match[str], month: int, day: int, year: str | None) -> None:
        """A day and month the words give, with its year, "next year" or "this year" if said,
        else the next time it comes round."""
        if year:
            add(m[0], date(int(year), month, day) if _valid(int(year), month, day) else None)
        elif (found := _in_year(low, m.end(), today, month, day)) is not None:
            add(f"{m[0]} {_YEAR_WORD.match(low, m.end())[1]} year", *found)  # type: ignore[index]
        else:
            add(m[0], _upcoming(today, month, day))

    for m in re.finditer(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)", low):
        try:
            add(m[0], date(int(m[1]), int(m[2]), int(m[3])))
        except ValueError:
            pass
    for m in re.finditer(rf"(?<![\w/]){_DAYNO}\s+(?:of\s+)?({_MONTH})\b(?:,?\s+(\d{{4}})\b)?", low):
        written(m, _MONTHS[m[2]], int(m[1]), m[3])
    for m in re.finditer(rf"\b({_MONTH})\.?\s+{_DAYNO}\b(?![\w:])(?:,?\s+(\d{{4}})\b)?", low):
        written(m, _MONTHS[m[1]], int(m[2]), m[3])
    for m in re.finditer(r"(?<![\w/.])(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?(?![\w/])", low):
        a, b = int(m[1]), int(m[2])
        year = int(m[3]) + (2000 if m[3] and len(m[3]) == 2 else 0) if m[3] else None
        readings = [(b, a)] + (
            [(a, b)] if a <= 12 and a != b else []
        )  # day first, then month first
        said = _YEAR_WORD.match(low, m.end())
        found: list[date | None] = []
        for mo, dy in readings:
            if not 1 <= mo <= 12:
                continue
            if year:
                found.append(date(year, mo, dy) if _valid(year, mo, dy) else None)
            elif said and (kept := _in_year(low, m.end(), today, mo, dy)):
                found.extend(kept)
            else:
                found.append(None if said else _upcoming(today, mo, dy))
        add(m[0], *found, ambiguous=len(readings) > 1)
    # A month on its own: the whole month's ends; "end of" is the last day, "mid" the 15th.
    month_on_its_own = (
        rf"(?:\b(end of|end|mid|early|late)[\s-]+)?\b({_MONTH})\b(?:,?\s+(\d{{4}})\b)?"
    )
    for m in re.finditer(month_on_its_own + r"(?!\s*\.?\s*\d{1,2}(?:st|nd|rd|th)?\b)", low):
        month = _MONTHS[m[2]]
        before = low[: m.start(2)]
        if re.search(r"\d(?:st|nd|rd|th)?\s+(?:of\s+)?$", before):
            continue  # "15 March" is one date, written out above
        if m[2] == "may" and not (
            m[1]
            or re.search(r"\b(in|by|of|until|before|after|from|since|next|this|during)\s+$", before)
        ):
            continue
        year = (
            int(m[3])
            if m[3]
            else (today.year if _month_ends(today.year, month)[1] >= today else today.year + 1)
        )
        first, last = _month_ends(year, month)
        if m[1] in ("end of", "end"):
            add(m[0], last)
        elif m[1] == "mid":
            add(m[0], date(year, month, 15))
        else:
            add(m[0], first, last)
    # Relative to today.
    if re.search(r"\b(today|tonight|this evening)\b", low):
        add("today", today)
    if re.search(r"\b(tomorrow|tmr|tmrw|tomorow)\b", low) and "day after tomorrow" not in low:
        add("tomorrow", today + timedelta(days=1))
    if "day after tomorrow" in low:
        add("the day after tomorrow", today + timedelta(days=2))
    if "yesterday" in low:
        add("yesterday", today - timedelta(days=1))
    for m in re.finditer(
        rf"\b(?:in|within|after|inside)(?:\s+the\s+next)?\s+{_AMOUNT}\s+{_UNIT}(?:'?s?\s+time)?",
        low,
    ):
        add(m[0], _shift(today, _count(m[1]), m[2]))
    for m in re.finditer(
        rf"\b{_AMOUNT}\s+{_UNIT}\s+(?:from\s+(?:now|today)|later|away|to\s+go)\b", low
    ):
        add(m[0], _shift(today, _count(m[1]), m[2]))
    for m in re.finditer(rf"\b{_AMOUNT}\s+{_UNIT}\s+ago\b", low):
        add(m[0], _shift(today, -_count(m[1]), m[2]))
    for m in re.finditer(r"\bnext\s+(week|month|year)\b", low):
        unit = m[1]
        if unit == "week":
            add(m[0], today + timedelta(days=7), _next_weekday(today, 0))
        elif unit == "month":
            add(m[0], _add_months(today, 1), *_month_ends(*_ym(_add_months(today, 1))))
        else:
            add(
                m[0],
                _add_months(today, 12),
                date(today.year + 1, 1, 1),
                date(today.year + 1, 12, 31),
            )
    for m in re.finditer(
        r"\bend of (?:the |this |next )?(week|month|year)\b|\b(month|year)[\s-]end\b", low
    ):
        unit = m[1] or m[2]
        nxt = "next" in m[0]
        if unit == "week":
            add(
                m[0],
                _next_weekday(today, 4, strictly_after=False),
                _next_weekday(today, 6, strictly_after=False),
            )
        elif unit == "month":
            add(m[0], _month_ends(*_ym(_add_months(today, 1 if nxt else 0)))[1])
        else:
            add(m[0], date(today.year + (1 if nxt else 0), 12, 31))
    for m in re.finditer(r"\bthis (month|year)\b", low):  # "24 books this year": by its end
        end = (
            _month_ends(today.year, today.month)[1] if m[1] == "month" else date(today.year, 12, 31)
        )
        add(m[0], end)
    for m in re.finditer(rf"\b(?:(next|this|coming|last)\s+)?({_WEEKDAY})\b", low):
        weekday = _WEEKDAYS[m[2]]
        if m[1] == "last":
            add(m[0], today - timedelta(days=(today.weekday() - weekday) % 7 or 7))
        elif m[1] == "next":
            nearest = _next_weekday(today, weekday)
            add(m[0], nearest, nearest + timedelta(days=7))
        elif m[1] in ("this", "coming"):
            add(m[0], _next_weekday(today, weekday, strictly_after=False))
        else:
            add(
                m[0],
                _next_weekday(today, weekday),
                _next_weekday(today, weekday, strictly_after=False),
            )
    if re.search(r"\b(this|the|next)\s+weekend\b", low):
        sat = _next_weekday(today, 5, strictly_after=False)
        extra = timedelta(days=7) if re.search(r"\bnext\s+weekend\b", low) else timedelta()
        add("the weekend", sat + extra, sat + extra + timedelta(days=1))
    holidays = (
        (r"\b(?:christmas|xmas)\b", (12, 25)), (r"\bchristmas eve\b", (12, 24)),
        (r"new year(?:'?s)? eve", (12, 31)), (r"\bnew year(?:'?s)?(?: day)?\b", (1, 1)),
        (r"\bvalentine'?s?\b", (2, 14)), (r"\bhalloween\b", (10, 31)),
        (r"\bnational day\b", (8, 9)),
    )  # fmt: skip
    for pattern, (month, day) in holidays:
        if re.search(pattern, low):
            add(pattern.strip(r"\b"), _upcoming(today, month, day))
    # Said again another way ("3/4 ... the 4th of March"): it is no longer in doubt.
    settled = {d for m in out if not m.ambiguous for d in m.dates}
    return [
        replace(m, ambiguous=False) if m.ambiguous and settled & set(m.dates) else m for m in out
    ]


def _ym(day: date) -> tuple[int, int]:
    return day.year, day.month


def _valid(year: int, month: int, day: int) -> bool:
    try:
        date(year, month, day)
    except ValueError:
        return False
    return True


def dates_in(text: str, today: date) -> frozenset[date]:
    return frozenset(d for m in date_mentions(text, today) for d in m.dates)


# --- names -------------------------------------------------------------------------------------

_LETTERS = re.compile(r"[^\W\d_]+")
_DATE_WORDS = frozenset(
    {*_MONTHS, *_WEEKDAYS, "christmas", "valentine", "halloween", "new", "year"}
)


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def words_in(text: str) -> frozenset[str]:
    """The words of ``text``, lower case and without accents."""
    return frozenset(_LETTERS.findall(_fold(text).casefold()))


def name_tokens(title: str, *, skip_first: bool = False) -> list[str]:
    """The words of ``title`` that read as names: the capitalised ones (not the first when
    ``skip_first``, which a sentence capitalises anyway), or every word when none is."""
    tokens = [t for t in _LETTERS.findall(_fold(title))]
    caps = [t for i, t in enumerate(tokens) if t[:1].isupper() and not (skip_first and i == 0)]
    chosen = caps if (caps or skip_first) else tokens
    return [t.casefold() for t in chosen if len(t) > 1 and t.casefold() not in _DATE_WORDS]


_EVERY = re.compile(
    r"\s*(?:/|(?:a|an|per|each|every|/)\s*)(?:week|wk|fortnight|month|mo|day|year|yr)\b"
    r"|\s*(?:weekly|monthly|daily|yearly|fortnightly)\b",
    re.IGNORECASE,
)
_CLAUSE = re.compile(r"\s+(?:for|on|to|towards)\s+[^,.;!?\n]{1,30}", re.IGNORECASE)


# --- the lot -----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RequestFacts:
    """Everything a request allows a draft to say."""

    text: str
    today: date
    numbers: frozenset[Decimal]
    dates: frozenset[date]
    words: frozenset[str]
    mentions: tuple[DateMention, ...]

    @classmethod
    def of(cls, request: str, today: date) -> "RequestFacts":
        mentions = tuple(date_mentions(request, today))
        return cls(
            request,
            today,
            numbers_in(request),
            frozenset(d for m in mentions for d in m.dates),
            words_in(request),
            mentions,
        )

    def has_number(self, value: Decimal | int | float | str) -> bool:
        return norm(value) in self.numbers

    def clock_seconds(self, value: Decimal) -> Decimal | None:
        """``value`` in seconds when it is a time the request writes as a clock (``16:10`` given
        as 970 seconds or 16.1667 minutes), or ``None``."""
        for t in _TIME.finditer(self.text):
            a, b, c = int(t[1]), int(t[2]), t[3]
            seconds = Decimal(a * 3600 + b * 60 + int(c)) if c else Decimal(a * 60 + b)
            if norm(value) in (norm(seconds), norm(seconds / 60)):
                return seconds
        return None

    def recurring(self, value: Decimal) -> str | None:
        """The words of the request that give ``value`` as an amount that repeats ("$60 a week
        for food", "500/month"), when every place the request writes that figure is one; else
        ``None``. Such an amount is a rate, never a one-off total."""
        phrases: list[str] = []
        for start, end, candidates in _digit_candidates(self.text):
            if norm(value) not in candidates:
                continue
            every = _EVERY.match(self.text, end)
            if every is None:
                return None  # the figure is also written as itself: a total
            sign = self.text[start - 1] if start and self.text[start - 1] in "$€£¥" else ""
            clause = _CLAUSE.match(self.text, every.end())
            phrases.append(f"{sign}{self.text[start : every.end()]}{clause[0] if clause else ''}")
        return phrases[0].strip() if phrases else None

    def has_date(self, value: date) -> bool:
        return value in self.dates

    def has_name(self, title: str, *, skip_first: bool = False) -> list[str]:
        """The name words of ``title`` that the request never uses (empty when all are there)."""
        return [t for t in name_tokens(title, skip_first=skip_first) if t not in self.words]

    def digits_ok(self, text: str) -> list[str]:
        """The digit tokens in ``text`` that the request cannot account for."""
        bad = []
        for start, end, candidates in _digit_candidates(text):
            if not candidates & self.numbers:
                bad.append(text[start:end].strip())
        return bad

    def left_out(self, figures: Iterable[Decimal], texts: Iterable[str]) -> list[str]:
        """The figures written in the request, dates aside, that neither ``figures`` nor any of
        ``texts`` holds. Some don't belong in a draft ("me and 2 friends"), so this is
        for telling the user, never a fault."""
        kept = {norm(f) for f in figures}.union(*(numbers_in(t) for t in texts))
        rest = self.text
        for m in self.mentions:
            rest = re.sub(re.escape(m.phrase), " ", rest, flags=re.IGNORECASE)
        missing = [
            rest[a - 1 if a and rest[a - 1] in "$€£¥" else a : b].strip()
            for a, b, may in _digit_candidates(rest)
            if not may & kept
        ]
        return list(dict.fromkeys(missing))

    def date_hint(self) -> str:
        """The dates the request gives, worked out, for the model; empty when it gives none."""
        return "; ".join(
            f"'{m.phrase}' = "
            + " or ".join(d.isoformat() for d in m.dates)
            + (" (ambiguous: day first or month first)" if m.ambiguous else "")
            for m in self.mentions
        )
