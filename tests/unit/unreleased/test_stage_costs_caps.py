"""Unit tests for Stage speech costs (stage.stt / stage.tts) and daily per-user caps."""

import json
from collections.abc import Iterator
from decimal import Decimal
from typing import Any
from uuid import UUID

import httpx
import pytest
from pydantic import ValidationError

from nexus.application import costs
from nexus.application.acting import acting_as
from nexus.domain.ledger import UserId
from nexus.infra.speech.openrouter import OpenRouterSpeech
from nexus.settings import Settings
from nexus.unreleased.stage.controller import FeasibilityItinerary, StageControllerImpl
from nexus.unreleased.stage.ops import StageOps
from nexus.unreleased.stage.schemas import (
    AudioEndMsg,
    AudioMsg,
    AudioStartMsg,
    ErrorMsg,
    TextTurnMsg,
    TranscriptMsg,
    VoiceStatusMsg,
)
from nexus.unreleased.stage.spend import (
    STAGE_STT_FEATURE,
    STAGE_TTS_FEATURE,
    STT_CAP_MESSAGE,
)
from nexus.unreleased.stage.voice import (
    FillerCache,
    GeminiTts,
    OpenRouterTranscriber,
    StreamingSpeaker,
    TtsError,
)

from .stage_fakes import USER, FakeSaver, FakeSpeaker, FakeStore, Wire

D = Decimal
OTHER_USER = UserId(UUID("00000000-0000-0000-0000-0000000000b2"))
TTS_URL = "https://openrouter.ai/api/v1/audio/speech"


@pytest.fixture
def charges() -> Iterator[list[costs.Charge]]:
    recorded: list[costs.Charge] = []
    costs.set_sink(recorded.append)
    try:
        yield recorded
    finally:
        costs.set_sink(None)


class FakeSpeechSpend:
    """In-memory ``SpeechSpend`` returning preset daily totals per (user, feature)."""

    def __init__(self, totals: dict[tuple[UserId, str], Decimal] | None = None) -> None:
        self._totals = dict(totals or {})
        self.queries: list[tuple[UserId, str]] = []

    async def spent_today(self, user_id: UserId, feature: str) -> Decimal:
        self.queries.append((user_id, feature))
        return self._totals.get((user_id, feature), D(0))


class EchoBrain:
    def __init__(self) -> None:
        self.texts: list[str] = []

    async def turn(self, text: str, ops: StageOps, turn_id: str) -> None:
        self.texts.append(text)
        await ops.say(f"Heard: {text}")


def _make_tts(handler: Any, *, model: str = "google/gemini-3.8-flash-lite-tts") -> GeminiTts:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GeminiTts(
        http=client,
        api_key="test-key",
        model=model,
        voice="Kore",
        url=TTS_URL,
    )


def _pcm_response(
    content: bytes = b"\x01\x02" * 40,
    *,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    base = {"Content-Type": "audio/pcm;rate=24000;channels=1"}
    if headers:
        base.update(headers)
    return httpx.Response(200, content=content, headers=base)


# --- Settings ----------------------------------------------------------------------------


def test_stage_speech_cap_settings_defaults_and_bounds() -> None:
    settings = Settings(_env_file=None, database_url="postgresql://u:p@db/nexus")
    assert settings.stage_stt_daily_cap_usd == D("1.00")
    assert settings.stage_tts_daily_cap_usd == D("1.00")

    zero = Settings(
        _env_file=None,
        database_url="postgresql://u:p@db/nexus",
        stage_stt_daily_cap_usd=D("0"),
        stage_tts_daily_cap_usd=D("0"),
    )
    assert zero.stage_stt_daily_cap_usd == D("0")
    assert zero.stage_tts_daily_cap_usd == D("0")

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="postgresql://u:p@db/nexus",
            stage_stt_daily_cap_usd=D("-0.01"),
        )
    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            database_url="postgresql://u:p@db/nexus",
            stage_tts_daily_cap_usd=D("-1"),
        )


# --- Costs: STT & TTS --------------------------------------------------------------------


async def test_stage_stt_records_cost_under_stage_stt_and_user(
    charges: list[costs.Charge],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "text": "Compare Higashiyama and Okazaki",
                "usage": {"seconds": 3.2, "input_tokens": 40, "output_tokens": 8, "cost": 0.0025},
            },
        )

    wire = Wire()
    brain = EchoBrain()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        speech = OpenRouterSpeech(http, api_key="k", model="openai/gpt-4o-mini-transcribe")
        controller = StageControllerImpl(
            USER,
            FakeStore(),
            wire.emit,
            wire.publish,
            itinerary=FeasibilityItinerary(),
            brain=brain,
            transcriber=OpenRouterTranscriber(speech),
            trip_saver=FakeSaver(),
            speaker=FakeSpeaker(),
        )
        await controller.handle(AudioStartMsg(mime="audio/webm;codecs=opus"))
        await controller.audio(b"audio-bytes")
        await controller.handle(AudioEndMsg())
        await controller.wait_turn()

    assert brain.texts == ["Compare Higashiyama and Okazaki"]
    assert len(charges) == 1
    charge = charges[0]
    assert (charge.feature, charge.user_id, charge.model) == (
        STAGE_STT_FEATURE,
        USER,
        "openai/gpt-4o-mini-transcribe",
    )
    assert (charge.calls, charge.input_tokens, charge.output_tokens, charge.cost) == (
        1,
        40,
        8,
        D("0.0025"),
    )


async def test_gemini_tts_records_char_count_when_no_cost_and_reads_provider_cost(
    charges: list[costs.Charge],
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        text = str(json.loads(request.content)["input"])
        if text == "With header cost.":
            return _pcm_response(headers={"X-OpenRouter-Cost": "0.00042"})
        if text == "With usage header.":
            return _pcm_response(
                headers={"X-OpenRouter-Usage": json.dumps({"cost": 0.0007, "input_tokens": 9})}
            )
        if text == "Boom.":
            return httpx.Response(500, json={"error": {"message": "upstream"}})
        return _pcm_response()

    tts = _make_tts(handler)
    try:
        with costs.scope(STAGE_TTS_FEATURE, user=USER):
            await tts.synth("Plain PCM reply.")
            await tts.synth("With header cost.")
            await tts.synth("With usage header.")
            with pytest.raises(TtsError):
                await tts.synth("Boom.")
    finally:
        await tts._http.aclose()

    assert len(charges) == 3
    plain, header_cost, usage_header = charges
    assert (plain.feature, plain.user_id, plain.model, plain.calls) == (
        STAGE_TTS_FEATURE,
        USER,
        "google/gemini-3.8-flash-lite-tts",
        1,
    )
    assert (plain.input_tokens, plain.output_tokens, plain.cost) == (
        len("Plain PCM reply."),
        0,
        D(0),
    )
    assert (header_cost.input_tokens, header_cost.cost) == (
        len("With header cost."),
        D("0.00042"),
    )
    assert (usage_header.input_tokens, usage_header.cost) == (9, D("0.0007"))


async def test_streaming_speaker_records_tts_under_user_and_cached_filler_records_nothing(
    charges: list[costs.Charge],
) -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        text = str(json.loads(request.content)["input"])
        calls.append(text)
        return _pcm_response(headers={"X-OpenRouter-Cost": "0.0001"})

    tts = _make_tts(handler)
    fillers = FillerCache(tts, phrases=("Comparing those two.",))
    wire = Wire()
    try:
        # Warming the filler cache records under stage.tts with no user, even if acting_as is set.
        with acting_as(USER):
            await fillers.warm()
        assert len(charges) == 1
        assert (charges[0].feature, charges[0].user_id, charges[0].calls) == (
            STAGE_TTS_FEATURE,
            None,
            1,
        )

        charges.clear()
        calls.clear()

        speaker = StreamingSpeaker(wire.emit, tts, fillers, user_id=USER)
        # Cached filler: emits audio, calls no provider, records zero charges.
        await speaker.speak("Comparing those two.", "turn-cached")
        await speaker.wait_idle()
        assert calls == []
        assert charges == []
        assert len(wire.of("voice.audio")) == 1

        # Fresh sentence: calls TTS and records under stage.tts for USER.
        await speaker.speak("Okazaki is calmer.", "turn-fresh")
        await speaker.wait_idle()
        assert calls == ["Okazaki is calmer."]
        assert len(charges) == 1
        assert (charges[0].feature, charges[0].user_id, charges[0].calls, charges[0].cost) == (
            STAGE_TTS_FEATURE,
            USER,
            1,
            D("0.0001"),
        )
    finally:
        await tts._http.aclose()


# --- Daily Caps: STT ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spent", "cap", "allowed"),
    [
        (D("0.50"), D("1.00"), True),  # under cap
        (D("1.00"), D("1.00"), False),  # at cap
        (D("1.50"), D("1.00"), False),  # over cap
        (D("0.00"), D("0.00"), False),  # zero cap disables Stage STT
    ],
)
async def test_stt_daily_cap_under_at_over_and_zero(
    spent: Decimal,
    cap: Decimal,
    allowed: bool,
    charges: list[costs.Charge],
) -> None:
    stt_requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal stt_requests
        stt_requests += 1
        return httpx.Response(200, json={"text": "Show Day 1", "usage": {"cost": 0.002}})

    spend = FakeSpeechSpend(
        {(USER, STAGE_STT_FEATURE): spent, (OTHER_USER, STAGE_STT_FEATURE): D("9.99")}
    )
    wire = Wire()
    brain = EchoBrain()
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        speech = OpenRouterSpeech(http, api_key="k", model="openai/gpt-4o-mini-transcribe")
        controller = StageControllerImpl(
            USER,
            FakeStore(),
            wire.emit,
            wire.publish,
            itinerary=FeasibilityItinerary(),
            brain=brain,
            transcriber=OpenRouterTranscriber(speech),
            trip_saver=FakeSaver(),
            speaker=FakeSpeaker(),
            speech_spend=spend,
            stt_daily_cap_usd=cap,
        )
        await controller.handle(AudioStartMsg(mime="audio/webm"))
        await controller.audio(b"audio")
        await controller.handle(AudioEndMsg())
        await controller.wait_turn()

    if allowed:
        assert stt_requests == 1
        assert brain.texts == ["Show Day 1"]
        assert wire.of("error") == []
        assert spend.queries == [(USER, STAGE_STT_FEATURE)]
        assert len(charges) == 1 and charges[0].feature == STAGE_STT_FEATURE
    else:
        assert stt_requests == 0
        assert brain.texts == []
        assert charges == []
        errors = [m for m in wire.emitted if isinstance(m, ErrorMsg)]
        assert len(errors) == 1
        assert errors[0].message == STT_CAP_MESSAGE
        assert "typing" in errors[0].message.lower()
        statuses = [m.state for m in wire.emitted if isinstance(m, VoiceStatusMsg)]
        assert statuses == ["idle"]
        if cap == 0:
            assert spend.queries == []
        else:
            assert spend.queries == [(USER, STAGE_STT_FEATURE)]


# --- Daily Caps: TTS ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("spent", "cap", "allowed"),
    [
        (D("0.50"), D("1.00"), True),  # under cap
        (D("1.00"), D("1.00"), False),  # at cap
        (D("1.25"), D("1.00"), False),  # over cap
        (D("0.00"), D("0.00"), False),  # zero cap disables Stage TTS
    ],
)
async def test_tts_daily_cap_under_at_over_and_zero(
    spent: Decimal,
    cap: Decimal,
    allowed: bool,
    charges: list[costs.Charge],
) -> None:
    tts_requests = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal tts_requests
        tts_requests += 1
        return _pcm_response(headers={"X-OpenRouter-Cost": "0.0005"})

    spend = FakeSpeechSpend(
        {(USER, STAGE_TTS_FEATURE): spent, (OTHER_USER, STAGE_TTS_FEATURE): D("9.99")}
    )
    wire = Wire()
    tts = _make_tts(handler)
    try:
        speaker = StreamingSpeaker(
            wire.emit,
            tts,
            user_id=USER,
            speech_spend=spend,
            daily_cap_usd=cap,
        )
        controller = StageControllerImpl(
            USER,
            FakeStore(),
            wire.emit,
            wire.publish,
            itinerary=FeasibilityItinerary(),
            brain=EchoBrain(),
            transcriber=OpenRouterTranscriber(
                OpenRouterSpeech(tts._http, api_key="k", model="openai/gpt-4o-mini-transcribe")
            ),
            trip_saver=FakeSaver(),
            speaker=speaker,
        )
        await controller.handle(TextTurnMsg(text="Compare areas"))
        await controller.wait_turn()
    finally:
        await tts._http.aclose()

    agent_lines = [
        m.text for m in wire.emitted if isinstance(m, TranscriptMsg) and m.role == "agent"
    ]
    assert agent_lines == ["Heard: Compare areas"]
    assert [m for m in wire.emitted if isinstance(m, ErrorMsg)] == []
    assert [m.state for m in wire.emitted if isinstance(m, VoiceStatusMsg)][-1] == "idle"

    audio_msgs = [m for m in wire.emitted if isinstance(m, AudioMsg)]
    if allowed:
        assert tts_requests == 1
        assert len(audio_msgs) >= 1
        assert spend.queries == [(USER, STAGE_TTS_FEATURE)]
        assert len(charges) == 1 and (charges[0].feature, charges[0].user_id) == (
            STAGE_TTS_FEATURE,
            USER,
        )
    else:
        assert tts_requests == 0
        assert audio_msgs == []
        assert charges == []
        if cap == 0:
            assert spend.queries == []
        else:
            assert spend.queries == [(USER, STAGE_TTS_FEATURE)]
