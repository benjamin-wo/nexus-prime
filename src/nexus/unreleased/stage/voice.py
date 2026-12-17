"""Server-side voice for the unreleased Stage demo: STT, sentence chunking, TTS, fillers, and
pipelined audio streaming with barge-in.

Matches the ``Transcriber`` and ``Speaker`` protocols expected by the Stage controller without
importing it. Audio bytes and user transcripts are never logged.
"""

import asyncio
import base64
import contextlib
import json
import logging
import re
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

import httpx

from nexus.application import costs
from nexus.application.acting import acting_as
from nexus.application.ports import SpeechToText
from nexus.application.speech import audio_format as _speech_audio_format
from nexus.domain.ledger import UserId
from nexus.unreleased.stage.ports import Emit
from nexus.unreleased.stage.schemas import AudioMsg, ErrorMsg, VoiceStatusMsg
from nexus.unreleased.stage.spend import (
    STAGE_STT_FEATURE,
    STAGE_TTS_FEATURE,
    SpeechSpend,
    is_capped,
)

log = logging.getLogger(__name__)

DEFAULT_SAMPLE_RATE = 24000
TTS_TIMEOUT = 15.0
LONG_CHUNK_CHARS = 140
TTS_ERROR_MESSAGE = "Couldn't speak that line"

KYOTO_VOCABULARY: tuple[str, ...] = (
    "Higashiyama",
    "Okazaki",
    "Arashiyama",
    "Nakagyo",
    "Nanzen-ji",
    "Kiyomizu-dera",
    "Keage",
    "Philosopher's Path",
    "Gion",
    "Fushimi Inari",
)

FILLER_PHRASES: tuple[str, ...] = (
    "Pulling that up now.",
    "Pulling up Kyoto now.",
    "Comparing those two.",
    "Let me check transit.",
    "Opening it.",
    "Sketching Day 1.",
    "Recalculating.",
    "Saving your draft.",
    "Here you go.",
)

_ABBREVIATIONS: frozenset[str] = frozenset(
    {
        "a.m.",
        "p.m.",
        "st.",
        "mr.",
        "mrs.",
        "ms.",
        "dr.",
        "prof.",
        "mt.",
        "jr.",
        "sr.",
        "vs.",
        "etc.",
        "e.g.",
        "i.e.",
        "no.",
        "ave.",
        "rd.",
        "blvd.",
        "fig.",
        "est.",
        "approx.",
        "min.",
        "hr.",
        "hrs.",
    }
)

_SENTENCE_END_RE = re.compile(r'([.!?]+)(["\')\]]*)(?=\s+|$)')
_DOTTED_ABBREV_RE = re.compile(r"^(?:[a-z]\.){2,}$")
_LONG_SPLIT_RE = re.compile(r"\s*\u2014\s*|(?<=;)\s*")
_RATE_PARAM_RE = re.compile(r"(?:^|;)\s*rate\s*=\s*(\d+)", re.IGNORECASE)
_FILLER_PUNCT_RE = re.compile(r"[^\w\s]|_")


class Transcriber(Protocol):
    async def transcribe(self, audio: bytes, mime: str) -> str: ...


class Speaker(Protocol):
    async def speak(self, text: str, turn_id: str) -> None: ...

    async def stop(self) -> None: ...


class TtsSynthesizer(Protocol):
    sample_rate: int

    async def synth(self, text: str) -> bytes: ...


class TtsError(Exception):
    """Text-to-speech request failed or returned a non-200 status."""

    def __init__(self, message: str, *, status: int | None = None, detail: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.detail = detail


def mime_to_audio_format(mime: str) -> str:
    """Map a browser MediaRecorder MIME type to the ``audio_format`` OpenRouterSpeech expects."""
    fmt = _speech_audio_format(mime)
    if fmt is None:
        raise ValueError(f"unsupported audio mime type: {mime!r}")
    return fmt


class OpenRouterTranscriber:
    """Adapter from the browser MediaRecorder MIME + bytes to ``OpenRouterSpeech``."""

    def __init__(
        self,
        speech: SpeechToText,
        names: Sequence[str] = KYOTO_VOCABULARY,
    ) -> None:
        self._speech = speech
        self._names = tuple(names)

    async def transcribe(self, audio: bytes, mime: str) -> str:
        fmt = mime_to_audio_format(mime)
        with costs.scope(STAGE_STT_FEATURE):
            transcript = await self._speech.transcribe(audio, fmt, names=self._names)
        return transcript.text.strip()


def _is_abbreviation(text: str, period_end: int) -> bool:
    """True when the single period ending at ``period_end`` closes a known abbreviation."""
    word_start = period_end
    while word_start > 0 and not text[word_start - 1].isspace():
        word_start -= 1
    token = text[word_start:period_end].lstrip("\"'([")
    if not token:
        return False
    lower = token.lower()
    if lower in _ABBREVIATIONS or _DOTTED_ABBREV_RE.match(lower):
        return True
    return len(token) == 2 and token[0].isupper() and token[0] != "I" and token[1] == "."


def split_sentences(text: str) -> list[str]:
    """Split text into speakable sentence chunks.

    Splits on ``.``, ``!``, ``?`` while keeping abbreviations like ``a.m.`` and ``St.`` intact,
    and splits chunks longer than 140 characters on em dashes and semicolons. Empty chunks are
    dropped.
    """
    cleaned = " ".join(text.split())
    if not cleaned:
        return []

    sentences: list[str] = []
    start = 0
    for match in _SENTENCE_END_RE.finditer(cleaned):
        punct = match.group(1)
        if punct == "." and _is_abbreviation(cleaned, match.end(1)):
            continue
        piece = cleaned[start : match.end()].strip()
        if piece:
            sentences.append(piece)
        start = match.end()
        while start < len(cleaned) and cleaned[start].isspace():
            start += 1

    if start < len(cleaned):
        tail = cleaned[start:].strip()
        if tail:
            sentences.append(tail)

    chunks: list[str] = []
    for sentence in sentences:
        if len(sentence) > LONG_CHUNK_CHARS:
            parts = [p.strip() for p in _LONG_SPLIT_RE.split(sentence) if p.strip()]
            chunks.extend(parts)
        else:
            chunks.append(sentence)
    return chunks


def parse_pcm_rate(content_type: str | None, default: int = DEFAULT_SAMPLE_RATE) -> int:
    """Parse ``rate=<hz>`` from an ``audio/pcm`` Content-Type header, else ``default``."""
    if not content_type:
        return default
    match = _RATE_PARAM_RE.search(content_type)
    if match is None:
        return default
    rate = int(match.group(1))
    return rate if rate > 0 else default


def _error_detail(response: httpx.Response) -> str:
    try:
        data: Any = response.json()
    except ValueError:
        text = response.text.strip()
        return text[:200] if text else response.reason_phrase
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message")
            if isinstance(msg, str) and msg.strip():
                return msg.strip()
        elif isinstance(err, str) and err.strip():
            return err.strip()
        for key in ("message", "detail"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return response.reason_phrase


def _tts_usage(response: httpx.Response, text: str) -> tuple[int, int, object]:
    """Read (input_tokens, output_tokens, cost) from a TTS response.

    Uses the provider response's usage/cost header or JSON field when present; otherwise
    records zero cost with the character count in ``input_tokens``.
    """
    usage: dict[str, Any] = {}
    for header in ("x-openrouter-usage", "x-usage"):
        raw = response.headers.get(header)
        if raw:
            try:
                parsed = json.loads(raw)
            except ValueError:
                parsed = None
            if isinstance(parsed, dict):
                usage = parsed
                break
    content_type = (response.headers.get("content-type") or "").lower()
    if not usage and "json" in content_type:
        try:
            data = response.json()
        except ValueError:
            data = None
        if isinstance(data, dict):
            raw_usage = data.get("usage")
            usage = raw_usage if isinstance(raw_usage, dict) else data

    cost: object = usage.get("cost")
    if cost is None:
        cost = usage.get("total_cost")
    if cost is None:
        for header in ("x-openrouter-cost", "x-usage-cost", "x-cost"):
            val = response.headers.get(header)
            if val is not None:
                cost = val
                break

    raw_in = usage.get("input_tokens")
    input_tokens = costs.to_count(raw_in) if raw_in is not None else len(text)
    output_tokens = costs.to_count(usage.get("output_tokens"))
    return input_tokens, output_tokens, cost if cost is not None else 0


class GeminiTts:
    """OpenRouter ``/audio/speech`` client returning raw 16-bit LE mono PCM."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        api_key: str,
        model: str,
        voice: str,
        url: str,
    ) -> None:
        self._http = http
        self._api_key = api_key
        self._model = model
        self._voice = voice
        self._url = url
        self.sample_rate: int = DEFAULT_SAMPLE_RATE

    async def synth(self, text: str) -> bytes:
        body = {
            "model": self._model,
            "input": text,
            "voice": self._voice,
            "response_format": "pcm",
        }
        try:
            response = await self._http.post(
                self._url,
                json=body,
                headers={"Authorization": f"Bearer {self._api_key}"},
                timeout=TTS_TIMEOUT,
            )
        except httpx.HTTPError as exc:
            raise TtsError(
                f"TTS request failed: {type(exc).__name__}",
                status=None,
                detail=type(exc).__name__,
            ) from exc
        if response.status_code != 200:
            detail = _error_detail(response)
            msg = (
                f"TTS HTTP {response.status_code}: {detail}"
                if detail
                else (f"TTS HTTP {response.status_code}")
            )
            raise TtsError(msg, status=response.status_code, detail=detail)
        self.sample_rate = parse_pcm_rate(response.headers.get("content-type"))
        input_tokens, output_tokens, cost = _tts_usage(response, text)
        costs.record(
            self._model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost=cost,
        )
        return response.content


def _normalize_filler(text: str) -> str:
    stripped = _FILLER_PUNCT_RE.sub("", text.casefold())
    return " ".join(stripped.split())


class FillerCache:
    """Process-wide pre-synthesised PCM cache for short Stage filler lines.

    Shared across WebSocket connections (one per process); ``StreamingSpeaker`` only reads from it.
    """

    def __init__(
        self,
        tts: TtsSynthesizer,
        phrases: Sequence[str] = FILLER_PHRASES,
    ) -> None:
        self._tts = tts
        self._phrases = tuple(phrases)
        self._entries: dict[str, tuple[bytes, int]] = {}

    async def warm(self) -> None:
        await asyncio.gather(*(self._warm_one(phrase) for phrase in self._phrases))

    async def _warm_one(self, phrase: str) -> None:
        try:
            with acting_as(None), costs.scope(STAGE_TTS_FEATURE, user=None):
                pcm = await self._tts.synth(phrase)
        except Exception as exc:
            log.warning("stage filler warm failed for %r: %s", phrase, exc)
            return
        if pcm:
            rate = getattr(self._tts, "sample_rate", DEFAULT_SAMPLE_RATE)
            self._entries[_normalize_filler(phrase)] = (pcm, rate)

    def get(self, text: str) -> bytes | None:
        entry = self._entries.get(_normalize_filler(text))
        return entry[0] if entry is not None else None

    def get_with_rate(self, text: str) -> tuple[bytes, int] | None:
        return self._entries.get(_normalize_filler(text))

    def __len__(self) -> int:
        return len(self._entries)


def _chunk_pcm(pcm: bytes, sample_rate: int) -> list[bytes]:
    """Slice 16-bit LE mono PCM into frames of at most ~0.5 s (aligned to 2-byte samples)."""
    if not pcm:
        return []
    max_bytes = max(2, (sample_rate // 2) * 2)
    return [pcm[i : i + max_bytes] for i in range(0, len(pcm), max_bytes)]


@dataclass(slots=True)
class _Prepared:
    text: str
    cached: tuple[bytes, int] | None = None
    task: asyncio.Task[tuple[bytes, int]] | None = None


class StreamingSpeaker:
    """Per-connection pipelined TTS speaker with barge-in and turn preemption.

    Enforces an optional per-user daily TTS spend cap before synthesizing; when over the cap,
    replies remain text-only (no audio frames and no error). Because costs are buffered before
    being flushed to ``model_costs``, calls in flight can overshoot the cap.
    """

    def __init__(
        self,
        emit: Emit,
        tts: TtsSynthesizer,
        fillers: FillerCache | None = None,
        *,
        user_id: UserId | None = None,
        speech_spend: SpeechSpend | None = None,
        daily_cap_usd: Decimal | None = None,
    ) -> None:
        self._emit = emit
        self._tts = tts
        self._fillers = fillers
        self._user_id = user_id
        self._speech_spend = speech_spend
        self._daily_cap_usd = daily_cap_usd
        self._queue: deque[str] = deque()
        self._active_turn_id: str | None = None
        self._turn_seq: int = 0
        self._turn_error_emitted: bool = False
        self._worker: asyncio.Task[None] | None = None
        self._inflight: set[asyncio.Task[tuple[bytes, int]]] = set()
        self._gen: int = 0
        self._idle_event: asyncio.Event = asyncio.Event()
        self._idle_event.set()
        self._hold_turn: str | None = None
        self._speaking: bool = False

    def hold(self, turn_id: str) -> None:
        """Keep "speaking" up across this turn's passes (filler, then reply).

        While held, the speaker never emits ``idle`` itself: the owner of the turn calls
        ``drain`` once the turn's text is complete and emits the final ``idle`` after it.
        """
        self._hold_turn = turn_id

    async def drain(self, turn_id: str) -> None:
        """Wait until everything queued has streamed (last frame out), then release the hold."""
        try:
            await self._idle_event.wait()
        finally:
            if self._hold_turn == turn_id:
                self._hold_turn = None
                self._speaking = False

    async def speak(self, text: str, turn_id: str) -> None:
        try:
            sentences = split_sentences(text)
            if not sentences:
                return
            if turn_id != self._active_turn_id:
                self._gen += 1
                my_gen = self._gen
                self._queue.clear()
                await self._cancel_tasks()
                if self._gen != my_gen:
                    return
                self._speaking = False
                self._active_turn_id = turn_id
                self._turn_seq = 0
                self._turn_error_emitted = False
            else:
                my_gen = self._gen
            if await is_capped(
                self._speech_spend, self._user_id, STAGE_TTS_FEATURE, self._daily_cap_usd
            ):
                return
            if self._gen != my_gen:
                return
            self._queue.extend(sentences)
            if self._worker is None or self._worker.done():
                self._idle_event.clear()
                gen = self._gen
                self._worker = asyncio.create_task(self._run(turn_id, gen))
        except Exception:
            log.exception("stage speaker failed to enqueue text for turn %s", turn_id)

    async def stop(self) -> None:
        self._gen += 1
        self._hold_turn = None
        self._speaking = False
        self._active_turn_id = None
        self._turn_seq = 0
        self._turn_error_emitted = False
        self._queue.clear()
        await self._cancel_tasks()
        self._idle_event.set()
        await self._emit(VoiceStatusMsg(state="listening"))

    async def wait_idle(self) -> None:
        """Wait until all currently queued sentences finish streaming (or are stopped)."""
        await self._idle_event.wait()

    async def _cancel_tasks(self) -> None:
        inflight = list(self._inflight)
        self._inflight.clear()
        worker = self._worker
        self._worker = None

        to_wait: list[asyncio.Task[Any]] = []
        for task in inflight:
            task.cancel()
            to_wait.append(task)
        if worker is not None and not worker.done():
            worker.cancel()
            to_wait.append(worker)
        if to_wait:
            done, _ = await asyncio.wait(to_wait, timeout=0.03)
            for task in done:
                if not task.cancelled():
                    with contextlib.suppress(Exception):
                        task.exception()

    async def _synth(self, text: str) -> tuple[bytes, int]:
        scope = (
            costs.scope(STAGE_TTS_FEATURE, user=self._user_id)
            if self._user_id is not None
            else costs.scope(STAGE_TTS_FEATURE)
        )
        with scope:
            pcm = await self._tts.synth(text)
        rate = getattr(self._tts, "sample_rate", DEFAULT_SAMPLE_RATE)
        return pcm, rate

    def _prepare(self, sentence: str) -> _Prepared:
        if self._fillers is not None:
            hit = self._fillers.get_with_rate(sentence)
            if hit is not None:
                return _Prepared(text=sentence, cached=hit)
        task = asyncio.create_task(self._synth(sentence))
        self._inflight.add(task)
        task.add_done_callback(self._inflight.discard)
        return _Prepared(text=sentence, task=task)

    async def _run(self, turn_id: str, gen: int) -> None:
        current: _Prepared | None = None
        lookahead: _Prepared | None = None
        try:
            while self._gen == gen:
                speaking = False
                emitted_last = False
                last_rate = DEFAULT_SAMPLE_RATE

                while self._gen == gen:
                    if current is None:
                        if lookahead is not None:
                            current = lookahead
                            lookahead = None
                        elif self._queue:
                            current = self._prepare(self._queue.popleft())
                        else:
                            break

                    if lookahead is None and self._queue:
                        lookahead = self._prepare(self._queue.popleft())

                    if current.cached is not None:
                        pcm, rate = current.cached
                    elif current.task is not None:
                        try:
                            pcm, rate = await current.task
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            log.warning("stage TTS failed for turn %s: %s", turn_id, exc)
                            if self._gen != gen:
                                return
                            if not self._turn_error_emitted:
                                self._turn_error_emitted = True
                                await self._emit(ErrorMsg(message=TTS_ERROR_MESSAGE))
                            current = None
                            continue
                    else:
                        current = None
                        continue

                    if self._gen != gen:
                        return

                    current = None
                    if lookahead is None and self._queue:
                        lookahead = self._prepare(self._queue.popleft())

                    chunks = _chunk_pcm(pcm, rate)
                    if not chunks:
                        continue

                    last_rate = rate
                    if not speaking:
                        if not self._speaking:
                            self._speaking = True
                            await self._emit(VoiceStatusMsg(state="speaking"))
                        if self._gen != gen:
                            return
                        speaking = True
                        emitted_last = False

                    for idx, chunk in enumerate(chunks):
                        if self._gen != gen:
                            return
                        if lookahead is None and self._queue:
                            lookahead = self._prepare(self._queue.popleft())
                        is_final_chunk = idx == len(chunks) - 1
                        is_last = is_final_chunk and lookahead is None and not self._queue
                        msg = AudioMsg(
                            turn_id=turn_id,
                            seq=self._turn_seq,
                            sample_rate=rate,
                            pcm_b64=base64.b64encode(chunk).decode("ascii"),
                            last=is_last,
                        )
                        self._turn_seq += 1
                        await self._emit(msg)
                        if is_last:
                            emitted_last = True

                if self._gen == gen and speaking:
                    if not emitted_last:
                        msg = AudioMsg(
                            turn_id=turn_id,
                            seq=self._turn_seq,
                            sample_rate=last_rate,
                            pcm_b64="",
                            last=True,
                        )
                        self._turn_seq += 1
                        await self._emit(msg)
                    if self._gen == gen and self._hold_turn != turn_id:
                        self._speaking = False
                        await self._emit(VoiceStatusMsg(state="idle"))

                if not self._queue:
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("stage speaker worker failed for turn %s", turn_id)
        finally:
            for item in (current, lookahead):
                if item is not None and item.task is not None and not item.task.done():
                    item.task.cancel()
            if self._gen == gen and not self._queue:
                if self._worker is asyncio.current_task():
                    self._worker = None
                self._idle_event.set()
