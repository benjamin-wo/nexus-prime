"""Text to speech through OpenRouter: ``POST /api/v1/audio/speech``, OpenAI-compatible JSON
in (``model``, ``input``, ``voice``, ``response_format``), raw audio bytes out.

Most models answer in mp3. Some (HeyGen, Gemini) only give raw PCM: 16-bit mono at 24 kHz,
which no browser plays as a file, so it is wrapped in a WAV header here.

Each model has its own voices, so the fallback carries its own voice. Model slugs need their
date suffix: OpenRouter refuses short ones.

The answer is audio, not JSON, so there is no usage block to read the cost from. Speech is
priced per input character, so the cost is the characters times the model's price in
``PRICE_PER_CHARACTER`` (OpenRouter's listed prompt price); a model not in it counts its
call and characters at no cost. Charges count under the ``speech_out`` feature, whoever
asked, with the characters as the input count.

The text and the audio are never logged. A log line holds the model, the characters and the
time taken.
"""

import logging
import struct
import time
from decimal import Decimal

import httpx

from nexus.application import costs
from nexus.application.ports import SpeakError, Speech

log = logging.getLogger(__name__)

URL = "https://openrouter.ai/api/v1/audio/speech"
TIMEOUT = 10.0  # seconds, for each model tried; a sentence usually takes one or two
FEATURE = "speech_out"
# US dollars per input character, from OpenRouter's model list (November 2026).
PRICE_PER_CHARACTER: dict[str, Decimal] = {
    "heygen/heygen-voice-1-turbo:free": Decimal(0),  # free until 30 Nov 2026
    "x-ai/grok-voice-tts-1.0": Decimal("0.000015"),
    "mistralai/voxtral-mini-tts-2603": Decimal("0.000016"),
}
# Models that only answer in PCM (OpenRouter refuses mp3 for them), by slug prefix.
PCM_ONLY = ("heygen/", "google/gemini-")
PCM_RATE = 24_000  # Hz, mono, 16-bit little-endian, as OpenRouter sends PCM


def pcm_only(model: str) -> bool:
    return model.startswith(PCM_ONLY)


def wav(pcm: bytes, rate: int = PCM_RATE) -> bytes:
    """Raw 16-bit mono PCM with the 44-byte RIFF header a browser needs to play it."""
    channels, width = 1, 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + len(pcm), b"WAVE",
        b"fmt ", 16, 1, channels, rate, rate * channels * width, channels * width, width * 8,
        b"data", len(pcm),
    )  # fmt: skip
    return header + pcm


class OpenRouterSpeaker:
    def __init__(
        self,
        http: httpx.AsyncClient,
        api_key: str,
        model: str,
        voice: str,
        fallback_model: str | None = None,
        fallback_voice: str | None = None,
        *,
        url: str = URL,
    ) -> None:
        self._http = http
        self._key = api_key
        self._model = model
        self._voice = voice
        self._fallback = fallback_model
        self._fallback_voice = fallback_voice or voice
        self._url = url

    async def speak(self, text: str) -> Speech:
        try:
            return await self._ask(self._model, self._voice, text)
        except SpeakError as first:
            if not self._fallback or self._fallback == self._model:
                raise
            log.warning("%s failed (%s); trying %s", self._model, first, self._fallback)
        return await self._ask(self._fallback, self._fallback_voice, text)

    async def _ask(self, model: str, voice: str, text: str) -> Speech:
        pcm = pcm_only(model)
        body = {
            "model": model,
            "input": text,
            "voice": voice,
            "response_format": "pcm" if pcm else "mp3",
        }
        started = time.monotonic()
        try:
            response = await self._http.post(
                self._url,
                json=body,
                headers={"Authorization": f"Bearer {self._key}"},
                timeout=TIMEOUT,
            )
        except httpx.HTTPError as exc:
            raise SpeakError(f"{model}: request failed: {type(exc).__name__}") from exc
        if response.status_code != 200:
            raise SpeakError(f"{model}: HTTP {response.status_code}")
        audio = response.content
        # An error can come back as JSON with a 200; only audio is an answer.
        if not audio or response.headers.get("content-type", "").startswith("application/json"):
            raise SpeakError(f"{model}: unexpected response")
        characters = len(text)
        price = PRICE_PER_CHARACTER.get(model)
        # Its own feature, so the cost page shows speech apart from the turn that wrote the
        # reply; the user stays whoever the request is for.
        with costs.scope(FEATURE):
            costs.record(
                model,
                input_tokens=characters,
                cost=0 if price is None else price * characters,
            )
        log.info(
            "spoke with %s: %d characters in %.2f s",
            model,
            characters,
            time.monotonic() - started,
        )
        return Speech(wav(audio), "audio/wav") if pcm else Speech(audio, "audio/mpeg")
