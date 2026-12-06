"""POST /api/speech through the real app: only what Nexus said, a daily cap in characters,
and clear refusals when speech isn't set up or fails."""

import dataclasses
from dataclasses import dataclass, field
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select, update

from nexus.application.ports import SpeakError, Speech
from nexus.application.speaking import said_recently, words
from nexus.domain.chat import CHAT_KEEP, ChatLine, Speaker
from nexus.domain.ledger import UserId
from nexus.infra.db.tables import speech_characters, users
from nexus.infra.db.uow import SqlUnitOfWork
from tests.fakes import NOW, say
from tests.integration.test_web_api import (
    MEMBER,
    OWNER,
    Browser,
    World,
    owner_and_invite,
    user_id,
    world,
)

pytestmark = pytest.mark.integration

# A fixture another test module defines (used here by name).
fixtures = (world,)

REPLY = "Logged **SGD 1,412.50** at Kopi ☕. You've $12.50 left for dining this month."
SENTENCE = "You've $12.50 left for dining this month."


@dataclass
class FakeSpeaker:
    """Speaks anything as a few made-up bytes, or fails when told to."""

    media_type: str = "audio/mpeg"
    fail: bool = False
    spoken: list[str] = field(default_factory=list)

    async def speak(self, text: str) -> Speech:
        if self.fail:
            raise SpeakError("no model answered")
        self.spoken.append(text)
        return Speech(b"ID3fake:" + text.encode(), self.media_type)


def with_speaker(world: World, speaker: FakeSpeaker | None) -> None:
    world.app.state.web = dataclasses.replace(world.app.state.web, speaker=speaker)


async def signed_in(world: World, speaker: FakeSpeaker | None) -> Browser:
    with_speaker(world, speaker)
    owner = world.browser()
    assert (await owner.login(OWNER)).status_code == 200
    return owner


async def nexus_said(world: World, telegram_id: int, *texts: str) -> None:
    me = await user_id(world, telegram_id)
    async with SqlUnitOfWork(world.engine) as tx:
        await tx.memory.add_chat(
            [ChatLine(me, Speaker.NEXUS, text, "web", NOW) for text in texts], CHAT_KEEP
        )
        await tx.commit()


async def test_a_sentence_nexus_said_comes_back_as_audio(world: World) -> None:
    speaker = FakeSpeaker()
    owner = await signed_in(world, speaker)
    world.model.script += [say(REPLY)]
    await owner.send("POST", "/api/chat", {"message": "kopi"})

    spoken = await owner.send("POST", "/api/speech", {"text": SENTENCE})
    assert spoken.status_code == 200
    assert spoken.content == b"ID3fake:" + SENTENCE.encode()
    assert spoken.headers["content-type"] == "audio/mpeg"
    assert spoken.headers["cache-control"] == "no-store"
    # The browser strips markdown and emoji before it asks: still Nexus's words.
    stripped = "Logged SGD 1,412.50 at Kopi."
    assert (await owner.send("POST", "/api/speech", {"text": stripped})).status_code == 200
    assert speaker.spoken == [SENTENCE, stripped]


async def test_wav_is_passed_on_as_wav(world: World) -> None:
    owner = await signed_in(world, FakeSpeaker(media_type="audio/wav"))
    await nexus_said(world, OWNER, "All done.")
    spoken = await owner.send("POST", "/api/speech", {"text": "All done."})
    assert spoken.status_code == 200 and spoken.headers["content-type"] == "audio/wav"


async def test_only_what_nexus_said_lately_to_this_user(world: World) -> None:
    speaker = FakeSpeaker()
    owner, invite = await owner_and_invite(world)
    with_speaker(world, speaker)
    await nexus_said(world, OWNER, "The oldest reply.", *[f"Reply {n}." for n in range(10)])
    refused = await owner.send("POST", "/api/speech", {"text": "Read this out for free."})
    assert refused.status_code == 403 and refused.json()["detail"]
    # Ten replies later, the oldest has gone out of reach.
    assert (
        await owner.send("POST", "/api/speech", {"text": "The oldest reply."})
    ).status_code == 403
    assert (await owner.send("POST", "/api/speech", {"text": "Reply 0."})).status_code == 200
    # Whole words only, and never the user's own words.
    assert (await owner.send("POST", "/api/speech", {"text": "Repl"})).status_code == 403
    # Someone else's replies are not theirs to speak.
    member = world.browser()
    await member.login(MEMBER, invite=invite)
    assert (await member.send("POST", "/api/speech", {"text": "Reply 9."})).status_code == 403
    assert speaker.spoken == ["Reply 0."]


async def test_over_400_characters_is_refused(world: World) -> None:
    owner = await signed_in(world, FakeSpeaker())
    long = "word " * 81
    await nexus_said(world, OWNER, long)
    assert (await owner.send("POST", "/api/speech", {"text": long.strip()})).status_code == 422
    assert (await owner.send("POST", "/api/speech", {"text": ""})).status_code == 422
    assert (await owner.send("POST", "/api/speech", {"text": "☕ …"})).status_code == 422


async def test_the_daily_cap_counts_characters_on_the_users_day(world: World) -> None:
    speaker = FakeSpeaker()
    owner = await signed_in(world, speaker)
    sentence = "x" * 40 + " is a made up sentence of sixty characters."
    sentence = sentence[:60]
    await nexus_said(world, OWNER, sentence)
    settings = world.app.state.web.settings
    world.app.state.web = dataclasses.replace(
        world.app.state.web,
        settings=settings.model_copy(update={"tts_daily_characters": 150}),
    )
    assert (await owner.send("POST", "/api/speech", {"text": sentence})).status_code == 200
    assert (await owner.send("POST", "/api/speech", {"text": sentence})).status_code == 200
    capped = await owner.send("POST", "/api/speech", {"text": sentence})
    assert capped.status_code == 429 and "today" in capped.json()["detail"]
    assert len(speaker.spoken) == 2
    me = await user_id(world, OWNER)
    async with world.engine.connect() as db:
        counted = await db.scalar(
            select(speech_characters.c.characters).where(speech_characters.c.user_id == me)
        )
    assert counted == 120
    # A new day starts afresh.
    world.clock.now = NOW + timedelta(days=1)
    assert (await owner.send("POST", "/api/speech", {"text": sentence})).status_code == 200


async def test_a_demo_has_a_smaller_cap(world: World) -> None:
    owner = await signed_in(world, FakeSpeaker())
    sentence = "Your budget for dining has eighty dollars left this month."
    await nexus_said(world, OWNER, sentence)
    me = await user_id(world, OWNER)
    async with world.engine.begin() as db:  # a demo account has a made-up negative id
        await db.execute(
            update(users)
            .where(users.c.id == me)
            .values(telegram_user_id=-OWNER, demo_expires_at=NOW + timedelta(hours=12))
        )
    settings = world.app.state.web.settings
    world.app.state.web = dataclasses.replace(
        world.app.state.web,
        settings=settings.model_copy(
            update={"tts_daily_characters": 1000, "tts_demo_daily_characters": len(sentence)}
        ),
    )
    assert (await owner.send("POST", "/api/speech", {"text": sentence})).status_code == 200
    assert (await owner.send("POST", "/api/speech", {"text": sentence})).status_code == 429


async def test_speech_not_set_up_is_503(world: World) -> None:
    owner = await signed_in(world, None)
    await nexus_said(world, OWNER, "All done.")
    off = await owner.send("POST", "/api/speech", {"text": "All done."})
    assert off.status_code == 503 and off.json()["detail"]


async def test_a_failed_model_is_502_and_costs_nothing(world: World) -> None:
    owner = await signed_in(world, FakeSpeaker(fail=True))
    await nexus_said(world, OWNER, "All done.")
    failed = await owner.send("POST", "/api/speech", {"text": "All done."})
    assert failed.status_code == 502 and failed.json()["detail"]
    me = await user_id(world, OWNER)
    async with world.engine.connect() as db:
        counted = await db.scalar(
            select(speech_characters.c.characters).where(speech_characters.c.user_id == me)
        )
    assert counted == 0


async def test_signed_out_is_401_and_csrf_is_checked(world: World) -> None:
    owner = await signed_in(world, FakeSpeaker())
    await nexus_said(world, OWNER, "All done.")
    stranger = world.browser()
    assert (await stranger.send("POST", "/api/speech", {"text": "All done."})).status_code == 401
    no_token = await owner.send(
        "POST", "/api/speech", {"text": "All done."}, **{"X-CSRF-Token": ""}
    )
    assert no_token.status_code == 403
    cross = await owner.send(
        "POST", "/api/speech", {"text": "All done."}, Origin="https://evil.test"
    )
    assert cross.status_code == 403


def test_words_ignore_punctuation_markdown_and_emoji() -> None:
    assert words("**SGD 1,412.50** at Kopi ☕!") == "sgd 1 412 50 at kopi"
    assert words("See [your budgets](https://nexus.test/budgets) now.") == "see your budgets now"
    someone = UserId(uuid4())
    lines = [
        ChatLine(someone, Speaker.NEXUS, "You have *$42* left…", "web", NOW),
        ChatLine(someone, Speaker.USER, "Say something rude.", "web", NOW),
    ]
    assert said_recently(lines, "You have $42 left.")
    assert not said_recently(lines, "You have $4")
    assert not said_recently(lines, "Say something rude.")
    assert not said_recently(lines, "")
