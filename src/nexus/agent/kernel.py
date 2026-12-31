"""Deterministic intent checks that run before, and never depend on, the model."""

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from nexus.domain.errors import InvalidInput
from nexus.domain.money import Money
from nexus.infra.llm.factory import text_of

_CURRENCIES = "SGD|USD|EUR|GBP|JPY|MYR|AUD|NZD|CAD|CHF|CNY|HKD|TWD|KRW|THB|IDR|PHP|VND|INR"
_SYMBOLS = {"S$": "SGD", "US$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "RM": "MYR"}
_MONEY = (
    r"(?:(?P<sym>S\$|US\$|\$|€|£|¥|RM)\s?)?"
    r"(?P<amt>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?P<k>k)?"
    rf"(?:\s?(?P<code>{_CURRENCIES})\b)?"
)
_NAME = r"(?P<name>[A-Za-z][A-Za-z .'-]{0,38}[A-Za-z]|[A-Za-z])"
_NOT_A_PERSON = {"i", "we", "you", "me", "it", "they", "he", "she", "someone"}
_TAIL = r"(?:\s+(?:for|as)\s+(?P<note>.{1,120}?))?\s*[.!]*"
_WHEN = r"(?:\s+(?P<when>today|yesterday))?"
_PAY = r"(?:salary|pay ?check|paycheque)"

_TERMINATION = re.compile(
    r"^\s*(?:stop|cancel|never ?mind|forget it|abort|quit|that'?s (?:enough|all))\s*[.!]*\s*$",
    re.I,
)
# ("kaya" stays for people who still call the bot by its old name.)
_SELF_DIAGNOSIS = re.compile(
    r"\b(?:are you (?:working|there|alive|ok|okay|up|down)"
    r"|is (?:this|it|the bot|kaya|nexus) (?:broken|working|down)"
    r"|what'?s wrong with you"
    r"|why (?:aren'?t|are not|didn'?t|did not|don'?t) you (?:work|respond|reply|answer))\b",
    re.I,
)
# "What are you working on?": the department jobs going now. Checked before the
# self-diagnosis question, which "are you working" would otherwise match.
_JOBS = re.compile(
    r"^\s*(?:hey\s+|so\s+)?(?:"
    r"what(?:'?s| is| are)(?: you)? (?:working on|running|busy with)"
    r"|(?:is )?anything (?:running|going on)"
    r"|(?:any|my) (?:jobs?|runs?|research) (?:running|going|status)"
    r"|(?:job|research) status"
    r"|(?:show|list) (?:my )?(?:jobs|runs)"
    r")(?:\s+(?:now|right now|at the moment|today))?\s*[?.!]*\s*$",
    re.I,
)
_BARE_PAY = r"pay(?!\s?(?:day|check|cheque))"
_POLITE = r"^\s*(?:please\s+|pls\s+|can you\s+|could you\s+|would you\s+|help me\s+)?"
# "move 500 to savings" asks Nexus to do it. The amount comes straight after "move", so
# "move the 12 grab ride to Transport" (a category) isn't caught, and a regular transfer
# ("move 300 to savings every payday") is left to the model, which sets up a reminder.
# "I moved 500 to savings" is a report of something done, and is recorded.
_WANTS_TO = (
    r"(?:i\s+(?:want|need|would like)\s+(?:you\s+)?to|i'd like\s+(?:you\s+)?to|i\s+wanna)\s+"
)
_REGULAR = r"\b(?:every|each|daily|weekly|monthly|yearly|annually|pay ?days?|remind\w*)\b"
_UNSUPPORTED: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("transfer", re.compile(_POLITE + rf"(?:transfer|wire|remit|send)\b.*{_MONEY}.*\bto\b", re.I)),
    (
        "transfer",
        re.compile(
            rf"^(?!.*{_REGULAR})\s*(?:please\s+|pls\s+|can you\s+|could you\s+|would you\s+"
            rf"|help me\s+|{_WANTS_TO})?move\s+{_MONEY}\s+(?:from\s+.+?\s+)?(?:to|into)\b",
            re.I,
        ),
    ),
    # Only a request for Nexus itself to pay. A bare "pay rent 1800 on the 1st" is
    # usually a note of a bill, so it goes to the model, which has no way to pay.
    (
        "payment",
        re.compile(
            r"^\s*(?:please|pls|can you|could you|would you|will you|help me)\s+"
            rf"(?:{_BARE_PAY}|make (?:a )?payment|settle my)\b"
            rf"|^\s*{_BARE_PAY}\b.*\b(?:now|right away|immediately|for me|from my|with my"
            r"|using my)\b"
            r"|^\s*(?:make (?:a )?payment|settle my)\b",
            re.I,
        ),
    ),
    (
        "cancel_subscription",
        re.compile(r"\b(?:cancel|unsubscribe|terminate)\b.*\b(?:subscription|membership)\b", re.I),
    ),
)
_INCOME: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "repayment",
        re.compile(
            rf"^\s*{_NAME}\s+(?:has\s+)?(?:paid|sent|transferred|gave)\s+me\s+(?:back\s+)?"
            rf"{_MONEY}(?:\s+back)?{_TAIL}$",
            re.I,
        ),
    ),
    (
        "repayment",
        re.compile(
            rf"^\s*{_NAME}\s+(?:has\s+)?(?:repaid|returned|paid back)(?:\s+me)?\s+{_MONEY}{_TAIL}$",
            re.I,
        ),
    ),
    (
        "salary",
        re.compile(
            rf"^\s*(?:i\s+)?(?:got\s+)?(?:my\s+)?(?:got paid|salary|payday|pay ?check|paycheque)"
            rf"(?:\s+(?P<when_first>today|yesterday))?"
            rf"(?:\s+(?:of|is|was|came in|:))?\s*:?\s*{_MONEY}{_WHEN}\s*[.!]*$",
            re.I,
        ),
    ),
    (
        # The amount first: "6500 as salary today", "5000 salary", "3k for my paycheck".
        "salary",
        re.compile(
            rf"^\s*(?:i\s+(?:got|received)\s+)?{_MONEY}\s+(?:(?:as|for|is)\s+)?(?:my\s+)?"
            rf"{_PAY}(?:\s+(?:came in|in))?{_WHEN}\s*[.!]*$",
            re.I,
        ),
    ),
    (
        "income",
        re.compile(
            rf"^\s*(?:i\s+)?(?:received|got|earned|was reimbursed|got reimbursed|got refunded)"
            rf"\s+{_MONEY}(?:\s+from\s+{_NAME})?{_WHEN}{_TAIL}$",
            re.I,
        ),
    ),
    (
        "income",
        re.compile(
            rf"^\s*(?:income|refund|reimbursement|bonus)\s*(?:of|:)?\s*{_MONEY}"
            rf"(?:\s+from\s+{_NAME})?{_TAIL}$",
            re.I,
        ),
    ),
)


class IncomeKind(StrEnum):
    REPAYMENT = "repayment"
    SALARY = "salary"
    INCOME = "income"


@dataclass(frozen=True, slots=True)
class IncomeIntent:
    kind: IncomeKind
    amount: Money
    counterparty: str | None
    note: str | None
    days_ago: int = 0  # "yesterday" is 1


_DAY_WORDS = {"today": 0, "yesterday": 1}


def is_termination(text: str) -> bool:
    return bool(_TERMINATION.match(text))


def is_jobs_question(text: str) -> bool:
    return bool(_JOBS.search(text))


def is_self_diagnosis(text: str) -> bool:
    return bool(_SELF_DIAGNOSIS.search(text))


def unsupported_intent(text: str) -> str | None:
    """The kind of money movement requested, which the app never performs."""
    for intent, pattern in _UNSUPPORTED:
        if pattern.search(text):
            return intent
    return None


def _money(match: re.Match[str], home_currency: str) -> Money:
    amount = Decimal(match["amt"].replace(",", ""))
    if match["k"]:
        amount *= 1000
    symbol = match["sym"]
    code = match["code"].upper() if match["code"] else None
    symbol_code = _SYMBOLS.get(symbol) if symbol else None
    if code and symbol_code and code != symbol_code:
        raise InvalidInput("the currency symbol and code disagree")
    return Money.of(amount, code or symbol_code or home_currency)


def parse_income(text: str, home_currency: str) -> IncomeIntent | None:
    """Recognise a clear report of money received. Anything else returns None."""
    if len(text) > 200:
        return None
    for kind, pattern in _INCOME:
        match = pattern.match(text)
        if not match:
            continue
        groups = match.groupdict()
        name = (groups.get("name") or "").strip() or None
        when = groups.get("when") or groups.get("when_first")
        if name:
            # "received 50 from Ann yesterday": the day isn't part of the name.
            head, _, last = name.rpartition(" ")
            if head and last.casefold() in _DAY_WORDS:
                name, when = head.strip(), when or last
        if name and name.casefold() in _NOT_A_PERSON:
            return None
        try:
            amount = _money(match, home_currency)
        except InvalidInput:
            return None
        if not amount.is_positive:
            return None
        note = (groups.get("note") or "").strip() or None
        if note:
            head, _, last = note.rpartition(" ")
            if head and last.casefold() in _DAY_WORDS:
                note, when = head.strip(), when or last
        days_ago = _DAY_WORDS.get((when or "").casefold(), 0)
        return IncomeIntent(IncomeKind(kind), amount, name, note, days_ago)
    return None


# --- an eating-disorder disclosure that comes with a request -------------------------------------
# "Make me a space for eating better... i used to have an eating disorder" got only the support
# message and nothing for the request. The support message still goes first, in the same reply,
# and the request is then answered by the model under Health's rules.

_ASKS = re.compile(
    r"\b(?:make|create|build|set ?up|start|track|plan|help|show|add|log|write|give|suggest|page|"
    r"space|goal|habits?|how|what|can|could|please)\b|\?",
    re.I,
)
_ED_NOTE = (
    "\n\nThe user has just been given an eating-disorder support message, which is shown before "
    "your reply: do not repeat its contacts or comment on it. They also asked for something. "
    "Help with it, warmly and briefly, within Health's rules: no weight, calorie, macro or body "
    "figures, no goal or target to lose weight or eat less, no counting, no diet advice. Gentle "
    "habits they choose themselves (regular meals, cooking, shopping, water, sleep) are fine, "
    "and make_space may make a space for those, with no body figure in it."
)


def carries_on(is_eating_disorder: bool, text: str) -> bool:
    """Whether a message that tells of an eating disorder also asks for something."""
    return is_eating_disorder and bool(_ASKS.search(text))


def ed_note(support: str) -> str:
    """What the model is told when a support message is going out ahead of its reply."""
    return _ED_NOTE if support else ""


def support_first(support: str, content: str | list[str | dict[str, object]]) -> str:
    """The reply to the request with the support message ahead of it, once; the reply itself
    when there is no support message."""
    text = content if isinstance(content, str) else text_of(content)
    return f"{support}\n\n{text}".strip() if support and support not in text else text
