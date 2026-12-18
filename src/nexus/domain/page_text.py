"""Choosing which part of a long web page to read for a question. Pure rules.

A page is cut into chunks, each is scored by how many of the question's words it has,
and the best go in, in page order, within a budget: always the start of the page (what it
is about), then the chunks that match, then the next chunks in order if there is room.
"""

import re

PAGE_BUDGET = 12_000
CHUNK = 800
GAP = "\n[...]\n"

_WORD = re.compile(r"\w+")
_STOP = frozenset(
    "the and for are was were with that this have has had not you your what when where "
    "which who how why does did can could would should will about from into than then "
    "there their they them its any all but out get got say says said tell page site".split()
)


def _stem(word: str) -> str:
    # "refund", "refunds" and "refunded" meet at "refun"; short words stay whole.
    return word[:5]


def _wanted(question: str) -> set[str]:
    words = (w for w in _WORD.findall(question.casefold()) if len(w) >= 3 and w not in _STOP)
    return {_stem(w) for w in words}


def chunks(page: str, size: int = CHUNK) -> list[str]:
    """The page in pieces of about ``size`` characters, cut at line breaks and, for a
    long line, at a space."""
    pieces: list[str] = []
    current = ""
    for line in page.splitlines():
        line = line.strip()
        if not line:
            continue
        while len(line) > size:
            cut = line.rfind(" ", 0, size)
            cut = size if cut <= 0 else cut + 1
            if current:
                pieces.append(current)
                current = ""
            pieces.append(line[:cut].strip())
            line = line[cut:].strip()
        if current and len(current) + len(line) + 1 > size:
            pieces.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line
    if current:
        pieces.append(current)
    return pieces


def _score(piece: str, wanted: set[str]) -> int:
    stems = [_stem(w) for w in _WORD.findall(piece.casefold())]
    distinct = len(wanted.intersection(stems))
    return distinct * 10 + min(sum(1 for s in stems if s in wanted), 9)


def relevant_text(page: str, question: str, budget: int = PAGE_BUDGET) -> str:
    """The page if it fits ``budget``; else its start and the chunks that best match the
    question's words, in page order, with ``[...]`` where text was left out."""
    if len(page) <= budget:
        return page
    pieces = chunks(page)
    wanted = _wanted(question)
    scores = [_score(p, wanted) for p in pieces]
    # The start first, then the best matches (earlier first on a tie).
    ranked = sorted(range(1, len(pieces)), key=lambda i: (-scores[i], i))
    order = [0, *(i for i in ranked if scores[i] > 0), *(i for i in ranked if scores[i] == 0)]
    chosen: set[int] = set()
    used = 0
    for i in order:
        cost = len(pieces[i]) + len(GAP)
        if used + cost > budget:
            continue
        chosen.add(i)
        used += cost
    out: list[str] = []
    previous = -1
    for i in sorted(chosen):
        if previous >= 0 and i != previous + 1:
            out.append(GAP.strip("\n"))
        out.append(pieces[i])
        previous = i
    if previous != len(pieces) - 1:
        out.append(GAP.strip("\n"))
    return "\n".join(out)
