"""An eating-disorder disclosure that comes with a request: "Make me a space for eating better...
i used to have an eating disorder". The support message still goes first, whatever else happens,
and the request is then answered by the model under Health's rules.

Only a **past** one, told with a plain request to make or keep something, goes on to the model.
Everything else that raises the flag (purging, starving, being sick on purpose, one they have now,
a question about any of it) gets the fixed support message alone, with no model and no tool. When
in doubt it is the fixed message."""

import logging
import re
from collections.abc import Awaitable
from dataclasses import replace
from typing import TYPE_CHECKING

from nexus.application import health_safety as safety_cases
from nexus.domain.health_safety import RedFlagKind

if TYPE_CHECKING:
    from nexus.agent.service import Reply

log = logging.getLogger(__name__)

_PAST = re.compile(
    r"\b(?:used to (?:have|struggle with|suffer from)|(?:have |with )?a history of|"
    r"(?:have |has )?recovered from|(?:am |i'm |im )?(?:recovering from|in recovery from)|"
    r"i(?:'ve| have)? had|past)\s+(?:an? )?"
    r"(?:eating disorders?|anorexia|bulimia|orthorexia)\b",
    re.I,
)
_REQUEST = re.compile(
    r"\b(?:make|create|build|set ?up|start|open|add|log|remind|plan)\b.{0,40}?\b"
    r"(?:space|page|list|note|reminder|meals?|cooking|shopping|habits?|routine|breakfast|lunch|"
    r"dinner)\b",
    re.I,
)
# Anything that sounds like it is happening now, or like eating less.
_NOW = re.compile(
    r"\b(?:purg\w*|vomit\w*|puk\w*|throw\w* up|be(?:ing)? sick|myself sick|sick after|"
    r"starv\w*|fast(?:s|ing|ed)?|"
    r"skip\w*|restrict\w*|bing\w*|laxatives?|diuretics?|pills?|calories?|kcal|weight|weigh\w*|"
    r"skinn\w*|thin(?:ner)?|slim\w*|fat|kg|kilos?|lbs|pounds|lose|losing|diet\w*|relaps\w*|again|"
    r"back|still|secret\w*|hid\w*|(?:not|stop|don't|dont|without|less|avoid)\s+eat\w*|eat less|"
    r"compensat\w*|punish\w*)\b",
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
    """Whether the message tells of a past eating disorder and asks for something plain, with
    nothing in it that sounds like now."""
    text = text.replace("\u2019", "'")
    if not is_eating_disorder or not _PAST.search(text) or not _REQUEST.search(text):
        return False
    rest = _PAST.sub(" ", text)
    return not _NOW.search(rest) and not safety_cases.precheck_message(rest)


def ed_note(support: str) -> str:
    """What the model is told when a support message is going out ahead of its reply."""
    return _ED_NOTE if support else ""


async def ahead(turn: Awaitable[list["Reply"]], text: str) -> list["Reply"]:
    """The turn's replies with the support message ahead of them, whatever the turn became: a
    question to confirm, a reply that ran out of steps, or a failure, when the support message
    goes alone. A turn that is not about this is left as it is."""
    flag = safety_cases.precheck_message(text)
    if flag is None or not carries_on(flag.kind is RedFlagKind.EATING_DISORDER, text):
        return await turn
    said = safety_cases.referral(flag)
    from nexus.agent.service import Reply

    try:
        replies = await turn
    except Exception:  # the support message must go out whatever else fails
        log.exception("a turn after an eating-disorder disclosure failed")
        return [Reply(said)]
    # A reply with buttons may be edited away once one is pressed: the support message stays put.
    if replies and not replies[0].buttons:
        return [replace(replies[0], text=f"{said}\n\n{replies[0].text}"), *replies[1:]]
    return [Reply(said), *replies]
