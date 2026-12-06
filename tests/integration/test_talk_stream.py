"""POST /api/chat/talk through the real app: a recording answered with the chat stream, the
transcript first (``heard``), then the turn's frames, run as a spoken turn. It takes the
recording under the same rules as /chat/voice (size, type, rate limit, demo, sign-in, CSRF).
All made-up."""

from collections.abc import AsyncIterator
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
from httpx import Response
from langchain_core.messages import SystemMessage
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.ext.asyncio import AsyncEngine

from nexus.agent.graph import SPOKEN_STYLE
from nexus.agent.service import Reply
from nexus.application.limits import RateLimiter
from nexus.application.users import find_telegram_user
from nexus.infra.db.uow import SqlUnitOfWork
from nexus.main import Overrides, create_app
from nexus.settings import Settings
from tests.fakes import (
    NOW,
    FakeSpeech,
    FakeTelegram,
    ScriptedModel,
    call,
    models,
    say,
    scripted,
    speech_down,
)
from tests.integration.test_agent import ledger
from tests.integration.test_voice_notes import AUDIO, LOG_LUNCH
from tests.integration.test_web_api import ORIGIN, OWNER, TOKEN, Browser, Clock, sse
from tests.integration.test_web_voice import TOO_LONG

pytestmark = pytest.mark.integration

NOT_SET_UP = "Voice notes aren't set up — mind typing it?"
UNCLEAR = "Couldn't make that out — mind typing it?"
NOT_HEARD = "I couldn't hear that right now — mind typing it?"


class Talk:
    def __init__(self, app: Any, browser: Browser, model: ScriptedModel, speech: FakeSpeech):
        self.app = app
        self.owner = browser
        self.model = model
        self.speech = speech

    async def post(
        self,
        audio: bytes = AUDIO,
        content_type: str = "audio/webm",
        *,
        field: str = "audio",
        csrf: str | None = None,
        origin: str = ORIGIN,
    ) -> Response:
        return await self.owner.client.post(
            "/api/chat/talk",
            files={field: ("talk", audio, content_type)},
            headers={"Origin": origin, "X-CSRF-Token": self.owner.csrf if csrf is None else csrf},
        )

    def system_prompts(self) -> list[str]:
        """The system prompt of each model call."""
        return [
            next(str(m.content) for m in seen if isinstance(m, SystemMessage))
            for seen in self.model.seen
        ]


def make_app(url: str, model: ScriptedModel, speech: FakeSpeech | None, **settings: Any) -> Any:
    return create_app(
        Settings(
            _env_file=None,
            database_url=url,
            telegram_bot_token=TOKEN,
            telegram_webhook_secret="hook",
            admin_telegram_chat_id=OWNER,
            web_origin=ORIGIN,
            default_timezone="UTC",
            openrouter_api_key=None,
            **settings,
        ),
        Overrides(
            models=models(model),
            speech=speech,
            telegram=FakeTelegram(),
            checkpointer=InMemorySaver(),
            clock=lambda: NOW,
        ),
    )


async def signed_in(app: Any) -> Browser:
    browser = Browser(app, Clock())
    assert (await browser.login(OWNER)).status_code == 200
    return browser


@pytest.fixture
async def talk(engine: AsyncEngine, empty_database_url: str) -> AsyncIterator[Talk]:
    model, speech = scripted(), FakeSpeech()
    app = make_app(empty_database_url, model, speech)
    async with app.router.lifespan_context(app):
        yield Talk(app, await signed_in(app), model, speech)


@pytest.fixture
async def talk_with_views(engine: AsyncEngine, empty_database_url: str) -> AsyncIterator[Talk]:
    model, speech = scripted(), FakeSpeech()
    app = make_app(empty_database_url, model, speech, panels_enabled=True)
    async with app.router.lifespan_context(app):
        yield Talk(app, await signed_in(app), model, speech)


async def test_the_transcript_comes_first_then_the_turn(talk: Talk) -> None:
    talk.model.script += LOG_LUNCH
    talk.speech.script += ["Lunch at Maxwell 8:40."]
    response = await talk.post(content_type="audio/webm;codecs=opus")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["x-accel-buffering"] == "no"
    assert response.text.startswith(": open\n\nevent: heard\n")
    events = sse(response)
    assert events[0] == ("heard", {"text": "Lunch at Maxwell 8.40."})
    assert [e for e, _ in events[1:-1]] == ["step"] * (len(events) - 2)
    [reply] = events[-1][1]
    assert reply["text"] == "Logged 8.40 at Maxwell."  # no "heard:" line: the caption showed it
    assert [b["data"] for row in reply["buttons"] for b in row] == ["act:undo"]
    assert talk.speech.heard == [(AUDIO, "webm")]  # the codec parameter is dropped


async def test_the_turn_runs_as_a_spoken_turn(talk: Talk) -> None:
    talk.model.script += [say("About fourteen hundred left.")]
    talk.speech.script += ["How's this month?"]
    assert (await talk.post()).status_code == 200
    [prompt] = talk.system_prompts()
    assert SPOKEN_STYLE in prompt
    # The flag is the run's: a typed message afterwards has no spoken style.
    talk.model.script += [say("Here.")]
    await talk.owner.send("POST", "/api/chat/stream", {"message": "and typed?"})
    assert SPOKEN_STYLE not in talk.system_prompts()[-1]


async def test_the_words_are_kept_in_the_chat_as_a_voice_notes_are(talk: Talk) -> None:
    talk.model.script += [say("Nothing yet.")]
    talk.speech.script += ["How much did I spend on Grab this month?"]
    await talk.post()
    history = (await talk.owner.get("/api/chat/history")).json()["lines"]
    assert [(x["role"], x["text"], x["channel"]) for x in history] == [
        ("user", "🎙 How much did I spend on Grab this month?", "web"),
        ("nexus", "Nothing yet.", "web"),
    ]


async def test_a_card_number_is_cut_down_before_it_is_shown_or_kept(talk: Talk) -> None:
    talk.model.script += [say("Noted.")]
    talk.speech.script += ["My card is 4111 1111 1111 1111"]
    events = sse(await talk.post())
    assert events[0][0] == "heard"
    assert "4111" not in events[0][1]["text"] and events[0][1]["text"].endswith("1111")
    assert "4111 1111 1111" not in str(talk.model.seen)
    assert "last 4 digits" in events[-1][1][0]["text"]


async def test_views_a_tool_opens_come_between_the_steps_and_the_replies(
    talk_with_views: Talk,
) -> None:
    talk = talk_with_views
    talk.model.script += [call("month_outlook", month="2026-10"), say("Quiet month.")]
    talk.speech.script += ["How was October?"]
    events = sse(await talk.post())
    assert [e for e, _ in events] == ["heard", "step", "step", "view.show", "replies"]
    shown = events[3][1]
    assert shown["view_id"] == "finance.month_outlook"
    assert shown["params"] == {"month": "2026-10"}
    assert shown["message_id"].startswith("web:")


async def test_no_view_frame_when_views_are_off(talk: Talk) -> None:
    talk.model.script += [call("month_outlook", month="2026-10"), say("Quiet month.")]
    talk.speech.script += ["How was October?"]
    events = sse(await talk.post())
    assert "view.show" not in [e for e, _ in events]
    assert events[-1][0] == "replies"


@pytest.mark.parametrize("heard", ["", "   "])
async def test_no_words_ends_with_an_error_and_no_turn(talk: Talk, heard: str) -> None:
    talk.speech.script += [heard]
    response = await talk.post()
    assert response.status_code == 200
    assert sse(response) == [("error", {"detail": UNCLEAR})]
    assert talk.model.seen == []  # no turn ran
    assert (await talk.owner.get("/api/chat/history")).json()["lines"] == []


async def test_a_failed_transcription_ends_with_an_error_and_no_turn(talk: Talk) -> None:
    talk.speech.script += [speech_down()]
    response = await talk.post()
    assert sse(response) == [("error", {"detail": NOT_HEARD})]
    assert talk.model.seen == []


async def test_a_turn_that_fails_ends_with_an_error_after_heard(
    talk: Talk, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*args: object, **kwargs: object) -> list[Reply]:
        raise RuntimeError("something internal")

    monkeypatch.setattr(talk.app.state.telegram.service, "handle_heard", broken)
    talk.speech.script += ["Hello there"]
    events = sse(await talk.post())
    assert [e for e, _ in events] == ["heard", "error"]
    assert events[-1][1] == {"detail": "Something went wrong on our side. Please try again."}


async def test_only_the_signed_in_user_with_the_csrf_token_may_send(talk: Talk) -> None:
    assert (await talk.post(csrf="wrong")).status_code == 403
    assert (await talk.post(csrf="")).status_code == 403
    assert (await talk.post(origin="https://evil.test")).status_code == 403
    stranger = Browser(talk.app, Clock())
    response = await stranger.client.post(
        "/api/chat/talk", files={"audio": ("n", AUDIO, "audio/webm")}, headers={"Origin": ORIGIN}
    )
    assert response.status_code == 401
    assert talk.speech.heard == []


async def test_a_recording_over_5_mb_is_refused(talk: Talk) -> None:
    response = await talk.post(bytes(5 * 1024 * 1024 + 1))
    assert response.status_code == 413
    assert response.json() == {"detail": TOO_LONG}
    # By its declared size, before the body is read.
    huge = await talk.post(bytes(5 * 1024 * 1024 + 200_000))
    assert huge.status_code == 413
    assert talk.speech.heard == []


async def test_exactly_5_mb_is_fine(talk: Talk) -> None:
    talk.speech.script += [""]
    assert (await talk.post(bytes(5 * 1024 * 1024))).status_code == 200


@pytest.mark.parametrize("content_type", ["audio/wav", "video/mp4", "text/plain", "audio/flac"])
async def test_other_types_are_refused(talk: Talk, content_type: str) -> None:
    assert (await talk.post(content_type=content_type)).status_code == 415
    assert talk.speech.heard == []


@pytest.mark.parametrize(
    "content_type", ["audio/webm", "audio/ogg", "audio/mp4", "audio/m4a", "audio/aac", "audio/mpeg"]
)
async def test_every_type_voice_notes_take_gets_through(talk: Talk, content_type: str) -> None:
    talk.speech.script += [""]
    assert (await talk.post(content_type=content_type)).status_code == 200


async def test_the_recording_must_be_the_audio_field(talk: Talk) -> None:
    assert (await talk.post(field="file")).status_code == 422
    assert (await talk.owner.send("POST", "/api/chat/talk", {"audio": "x"})).status_code == 422


async def test_the_voice_rate_limit_is_shared_with_voice_notes(talk: Talk) -> None:
    service = talk.app.state.telegram.service
    service._limiter = RateLimiter(rules={"voice": ((2, timedelta(hours=1)),)}, clock=lambda: NOW)
    talk.speech.script += ["", ""]
    assert (await talk.post()).status_code == 200
    assert (await talk.post()).status_code == 200
    third = await talk.post()
    assert third.status_code == 429
    assert "voice notes" in third.json()["detail"]
    assert len(talk.speech.heard) == 2


async def test_without_a_speech_model_it_is_503(
    engine: AsyncEngine, empty_database_url: str
) -> None:
    app = make_app(empty_database_url, scripted(), None)
    async with app.router.lifespan_context(app):
        browser = await signed_in(app)
        response = await Talk(app, browser, scripted(), FakeSpeech()).post()
    assert response.status_code == 503
    assert response.json() == {"detail": NOT_SET_UP}


async def test_the_turn_acts_for_the_signed_in_user_only(talk: Talk, engine: AsyncEngine) -> None:
    talk.model.script += [call("log_expense", amount="4.20", merchant="Kopi"), say("Logged.")]
    talk.speech.script += ["kopi 4.20"]
    await talk.post()
    owner = await find_telegram_user(SqlUnitOfWork(engine), OWNER)
    assert owner is not None
    assert await ledger(lambda: SqlUnitOfWork(engine), owner.id) == [("out", Decimal("4.20"))]


async def test_stop_is_the_same_endpoint_as_for_a_typed_turn(talk: Talk) -> None:
    assert (await talk.owner.send("POST", "/api/chat/stop")).status_code == 204
