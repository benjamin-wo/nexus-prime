"""The OpenRouter speech (text to speech) client against a fake server (httpx's mock
transport)."""

import json
import logging
import struct
from decimal import Decimal
from typing import Any

import httpx
import pytest

from nexus.application import costs
from nexus.application.ports import SpeakError, Speech
from nexus.infra.speech.openrouter_tts import (
    PRICE_PER_CHARACTER,
    TIMEOUT,
    URL,
    OpenRouterSpeaker,
    wav,
)

TEXT = "You have about fourteen hundred dollars left this month."
MP3 = b"ID3-made-up-mp3-audio"
SECRET_KEY = "sk-or-test-key"
FIRST, FALLBACK = "mistralai/voxtral-mini-tts-2603", "x-ai/grok-voice-tts-1.0"


def audio(content: bytes = MP3) -> httpx.Response:
    return httpx.Response(200, content=content, headers={"content-type": "audio/mpeg"})


class Server:
    """Answers each request from a script of responses or exceptions."""

    def __init__(self, *steps: httpx.Response | Exception) -> None:
        self.steps = list(steps)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    @property
    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests]

    def client(self, fallback: str | None = FALLBACK) -> OpenRouterSpeaker:
        http = httpx.AsyncClient(transport=httpx.MockTransport(self))
        return OpenRouterSpeaker(http, SECRET_KEY, FIRST, "en_paul_neutral", fallback, "eve")


@pytest.fixture
def charges() -> Any:
    seen: list[costs.Charge] = []
    costs.set_sink(seen.append)
    yield seen
    costs.set_sink(None)


async def test_it_posts_the_text_and_returns_the_audio() -> None:
    server = Server(audio())
    assert await server.client().speak(TEXT) == Speech(MP3, "audio/mpeg")
    (request,) = server.requests
    assert (request.method, str(request.url)) == ("POST", URL)
    assert request.headers["authorization"] == f"Bearer {SECRET_KEY}"
    assert server.bodies[0] == {
        "model": FIRST, "input": TEXT, "voice": "en_paul_neutral", "response_format": "mp3"
    }  # fmt: skip
    assert request.extensions["timeout"]["read"] == TIMEOUT


async def test_each_call_counts_under_speech_out_by_the_character(
    charges: list[costs.Charge],
) -> None:
    with costs.scope("chat"):
        await Server(audio()).client().speak(TEXT)
    (charge,) = charges
    assert (charge.feature, charge.model, charge.calls) == ("speech_out", FIRST, 1)
    assert charge.input_tokens == len(TEXT)
    assert charge.cost == PRICE_PER_CHARACTER[FIRST] * len(TEXT)
    assert costs.current_feature() == "unknown"  # the scope is put back


async def test_a_model_without_a_price_counts_at_no_cost(charges: list[costs.Charge]) -> None:
    http = httpx.AsyncClient(transport=httpx.MockTransport(Server(audio())))
    await OpenRouterSpeaker(http, SECRET_KEY, "vendor/new-tts-2027", "v").speak("Hi.")
    assert (charges[0].input_tokens, charges[0].cost) == (3, Decimal(0))


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(400, json={"error": {"code": 400, "message": "no such model"}}),
        httpx.Response(503, json={"error": {"code": 503, "message": "down"}}),
        httpx.Response(200, json={"error": {"message": "sorry"}}),
        audio(b""),
        httpx.ReadTimeout("slow"),
        httpx.ConnectError("refused"),
    ],
)
async def test_the_fallback_speaks_with_its_own_voice_when_the_first_fails(
    failure: httpx.Response | Exception,
) -> None:
    server = Server(failure, audio(b"fallback-mp3"))
    assert await server.client().speak(TEXT) == Speech(b"fallback-mp3", "audio/mpeg")
    first, second = server.bodies
    assert (first["model"], first["voice"]) == (FIRST, "en_paul_neutral")
    assert (second["model"], second["voice"]) == (FALLBACK, "eve")
    assert second["input"] == TEXT


async def test_when_both_fail_it_raises_without_the_text() -> None:
    server = Server(httpx.Response(503), httpx.ReadTimeout("slow"))
    with pytest.raises(SpeakError) as raised:
        await server.client().speak(TEXT)
    assert FALLBACK in str(raised.value)
    assert TEXT not in str(raised.value)
    assert len(server.requests) == 2


async def test_without_a_fallback_the_first_failure_is_final() -> None:
    server = Server(httpx.Response(503))
    with pytest.raises(SpeakError):
        await server.client(fallback=None).speak(TEXT)
    assert len(server.requests) == 1


async def test_neither_the_text_nor_the_audio_is_logged(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    await Server(httpx.Response(500), audio()).client().speak(TEXT)
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert FALLBACK in logged and str(len(TEXT)) in logged  # model and characters only
    assert TEXT not in logged and "fourteen" not in logged
    assert MP3.decode() not in logged
    assert SECRET_KEY not in logged


async def test_a_pcm_only_model_is_asked_for_pcm_and_answers_a_playable_wav() -> None:
    pcm = b"\x01\x00\xff\xff" * 10  # twenty 16-bit samples
    server = Server(httpx.Response(200, content=pcm, headers={"content-type": "audio/pcm"}))
    http = httpx.AsyncClient(transport=httpx.MockTransport(server))
    speaker = OpenRouterSpeaker(http, SECRET_KEY, "heygen/heygen-voice-1-turbo:free", "nadine")

    speech = await speaker.speak(TEXT)

    assert server.bodies[0]["response_format"] == "pcm"
    assert speech.media_type == "audio/wav"
    assert speech.audio == wav(pcm)


def test_wav_header_describes_24_khz_mono_16_bit() -> None:
    pcm = b"\x00\x00" * 24_000  # one second
    out = wav(pcm)

    assert out[:4] == b"RIFF" and out[8:16] == b"WAVEfmt "
    channels, rate, byte_rate, align, bits = struct.unpack("<HIIHH", out[22:36])
    assert (channels, rate, byte_rate, align, bits) == (1, 24_000, 48_000, 2, 16)
    assert out[36:40] == b"data" and struct.unpack("<I", out[40:44])[0] == len(pcm)
    assert len(out) == 44 + len(pcm)
