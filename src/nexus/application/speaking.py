"""Spoken replies: a sentence Nexus said, turned into audio for the web canvas.

Only text Nexus actually said may be spoken, so ``POST /api/speech`` is never a free
text-to-speech service: the sentence must be found in one of the user's last few replies
as kept in the chat (``chat_log``). The comparison is on words, not characters. A kept reply
has already been through ``voice.sent`` (emoji gone for a user who chose none) and ``clip``
(cut at 4,000 characters), and the browser strips markdown, emoji and links before it asks,
so the two sides seldom match letter for letter. Both are reduced to their words (letters and
digits, case folded, everything else a single space) and the sentence's words must appear as
a run of whole words in one reply. Punctuation, emoji, markdown and spacing then never matter,
while a sentence Nexus didn't say still doesn't match.

Speech is billed per character, so each user has a daily allowance of characters on their
own date (``TTS_DAILY_CHARACTERS``, smaller for a public demo), counted in the database
before the speech is made and given back if it fails. The text and the audio are never
logged or kept.
"""

import logging
import re
from collections.abc import Callable, Sequence
from datetime import datetime
from zoneinfo import ZoneInfo

from nexus.application.limits import RateLimited
from nexus.application.ports import Speaker, SpeakError, Speech, UnitOfWork
from nexus.domain.chat import ChatLine
from nexus.domain.chat import Speaker as Role
from nexus.domain.errors import Forbidden, InvalidInput
from nexus.domain.ledger import User

log = logging.getLogger(__name__)

MAX_CHARACTERS = 400  # one sentence, or two short ones; a reply is split before it is sent
RECENT_REPLIES = 10  # Nexus's last replies a sentence may come from
# How far back to read the chat for them: a turn is one user line and a reply or two.
_LINES_READ = 40

NOT_SAID = "Only something Nexus said can be spoken."
NOTHING_TO_SAY = "There are no words in that to speak."
DAILY_CAP = "That's all the spoken replies for today. Replies still show as text."

_NOT_WORD = re.compile(r"[\W_]+")
# A markdown link's target, "[label](https://...)": the browser speaks only the label.
_LINK_TARGET = re.compile(r"\]\([^)\s]*\)")


def words(text: str) -> str:
    """``text`` reduced to its words: link targets dropped, case folded, every run of
    anything that isn't a letter or digit (punctuation, emoji, markdown, spacing) one
    space."""
    return _NOT_WORD.sub(" ", _LINK_TARGET.sub(" ", text).casefold()).strip()


def said_recently(lines: Sequence[ChatLine], text: str) -> bool:
    """Whether ``text`` is, word for word, part of one of Nexus's last ``RECENT_REPLIES``
    replies in ``lines`` (oldest first). Whole words only: "4" doesn't match in "42"."""
    wanted = words(text)
    if not wanted:
        return False
    replies = [x for x in lines if x.role is Role.NEXUS][-RECENT_REPLIES:]
    return any(f" {wanted} " in f" {words(x.text)} " for x in replies)


async def speak_reply(
    uow: Callable[[], UnitOfWork],
    speaker: Speaker,
    user: User,
    text: str,
    *,
    now: datetime,
    daily_cap: int,
) -> Speech:
    """The audio for ``text``, a sentence Nexus said to ``user`` lately. ``Forbidden`` if it
    didn't say it, ``RateLimited`` past the user's ``daily_cap`` characters for their day,
    ``SpeakError`` (with the characters given back) when no model could speak it."""
    if not words(text):
        raise InvalidInput(NOTHING_TO_SAY)
    async with uow() as tx:
        lines = await tx.memory.chat(user.id, _LINES_READ)
    if not said_recently(lines, text):
        raise Forbidden(NOT_SAID)
    day = now.astimezone(ZoneInfo(user.timezone)).date()
    characters = len(text)
    async with uow() as tx:
        allowed = await tx.speech.reserve(user.id, day, characters, daily_cap)
        if allowed:
            await tx.commit()
    if not allowed:
        log.info("spoken replies: a user's daily characters are used up")
        raise RateLimited(DAILY_CAP)
    try:
        return await speaker.speak(text)
    except SpeakError:
        try:
            async with uow() as tx:
                await tx.speech.release(user.id, day, characters)
                await tx.commit()
        except Exception:
            # Counting a failed sentence errs on the side of the cap: no harm done.
            log.exception("couldn't give back the characters of failed speech")
        raise
