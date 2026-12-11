"""Unit tests for server-side Stage voice (STT, chunking, TTS, fillers, streaming speaker)."""

import asyncio
import base64
import json
import time
from typing import Any

import httpx
import pytest

from nexus.infra.speech.openrouter import OpenRouterSpeech
from nexus.settings import Settings
from nexus.unreleased.stage.controller import FeasibilityItinerary, StageControllerImpl
from nexus.unreleased.stage.ops import StageOps
from nexus.unreleased.stage.schemas import (
    AudioMsg,
    BargeInMsg,
    ErrorMsg,
    ServerMessage,
    TextTurnMsg,
    VoiceStatusMsg,
)
from nexus.unreleased.stage.voice import (
    FILLER_PHRASES,
    KYOTO_VOCABULARY,
    TTS_ERROR_MESSAGE,
    FillerCache,
    GeminiTts,
    OpenRouterTranscriber,
    Speaker,
    StreamingSpeaker,
    Transcriber,
    TtsError,
    mime_to_audio_format,
    parse_pcm_rate,
    split_sentences,
)

from .stage_fakes import USER, FakeSaver, FakeStore, Wire

TTS_URL = "https://openrouter.ai/api/v1/audio/speech"


def _make_tts(handler: Any, *, model: str = "google/gemini-3.8-flash-lite-tts") -> GeminiTts:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GeminiTts(
        http=client,
        api_key="test-key",
        model=model,
        voice="Kore",
        url=TTS_URL,
    )


# --- Settings ----------------------------------------------------------------------------


def test_stage_tts_settings_defaults() -> None:
    settings = Settings(_env_file=None, database_url="postgresql://u:p@db/nexus")
    assert settings.stage_tts_model == "google/gemini-3.8-flash-lite-tts"
    assert settings.stage_tts_voice == "Kore"
    assert settings.stage_tts_url == "https://openrouter.ai/api/v1/audio/speech"


# --- MIME mapping & OpenRouterTranscriber ------------------------------------------------


@pytest.mark.parametrize(
    ("mime", "expected"),
    [
        ("audio/webm;codecs=opus", "webm"),
        ("audio/webm", "webm"),
        ("AUDIO/WEBM; codecs=opus", "webm"),
        ("audio/ogg;codecs=opus", "ogg"),
        ("audio/ogg", "ogg"),
        ("audio/mp4", "m4a"),
        ("audio/mp4;codecs=mp4a.40.2", "m4a"),
    ],
)
def test_mime_to_audio_format(mime: str, expected: str) -> None:
    assert mime_to_audio_format(mime) == expected


def test_mime_to_audio_format_rejects_unknown() -> None:
    with pytest.raises(ValueError, match="unsupported audio mime"):
        mime_to_audio_format("text/plain")


@pytest.mark.parametrize(
    ("mime", "expected_format"),
    [
        ("audio/webm;codecs=opus", "webm"),
        ("audio/ogg;codecs=opus", "ogg"),
        ("audio/mp4", "m4a"),
    ],
)
async def test_openrouter_transcriber_maps_mime_passes_kyoto_names_and_strips(
    mime: str, expected_format: str
) -> None:
    captured: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured.append(body)
        return httpx.Response(200, json={"text": "  Compare Higashiyama and Okazaki.  "})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        speech = OpenRouterSpeech(http, api_key="test-key", model="openai/gpt-4o-mini-transcribe")
        transcriber: Transcriber = OpenRouterTranscriber(speech)
        text = await transcriber.transcribe(b"raw-audio-bytes", mime)

    assert text == "Compare Higashiyama and Okazaki."
    assert len(captured) == 1
    assert captured[0]["input_audio"]["format"] == expected_format
    assert captured[0]["input_audio"]["data"] == base64.b64encode(b"raw-audio-bytes").decode()
    prompt = captured[0]["provider"]["options"]["openai"]["prompt"]
    for place in KYOTO_VOCABULARY:
        assert place in prompt


# --- split_sentences ---------------------------------------------------------------------


def test_split_sentences_basic_and_empties() -> None:
    assert split_sentences("") == []
    assert split_sentences("   \n\t  ") == []
    assert split_sentences("One. Two! Three?") == ["One.", "Two!", "Three?"]
    assert split_sentences("  First line.\n\nSecond line!  ") == ["First line.", "Second line!"]


def test_split_sentences_preserves_abbreviations_and_decimals() -> None:
    text = "Walkable before 8 a.m. near St. Luke's. Coffee is $4.50 at 9 p.m. too!"
    assert split_sentences(text) == [
        "Walkable before 8 a.m. near St. Luke's.",
        "Coffee is $4.50 at 9 p.m. too!",
    ]
    assert split_sentences("Open before 8 a.m.") == ["Open before 8 a.m."]
    assert split_sentences("Meet Dr. Sato on Mt. Hiei. Then grab tea.") == [
        "Meet Dr. Sato on Mt. Hiei.",
        "Then grab tea.",
    ]


def test_split_sentences_long_em_dash_and_semicolon() -> None:
    short = "Okazaki is quiet — great for coffee; Higashiyama is lively."
    assert len(short) <= 140
    assert split_sentences(short) == [short]

    long_dash = (
        "Okazaki sits right beside the canal with quiet side streets and early coffee shops "
        "open before the crowds — Higashiyama has historic lanes right at the temple gates."
    )
    assert len(long_dash) > 140
    assert split_sentences(long_dash) == [
        "Okazaki sits right beside the canal with quiet side streets and early coffee shops "
        "open before the crowds",
        "Higashiyama has historic lanes right at the temple gates.",
    ]

    long_semi = (
        "Start at Keage Incline right after sunrise while the cherry blossoms are still quiet "
        "and empty; then walk the Philosopher's Path north toward Nanzen-ji for coffee."
    )
    assert len(long_semi) > 140
    assert split_sentences(long_semi) == [
        "Start at Keage Incline right after sunrise while the cherry blossoms are still quiet "
        "and empty;",
        "then walk the Philosopher's Path north toward Nanzen-ji for coffee.",
    ]


# --- GeminiTts ---------------------------------------------------------------------------


def test_parse_pcm_rate() -> None:
    assert parse_pcm_rate("audio/pcm;rate=24000;channels=1") == 24000
    assert parse_pcm_rate("audio/pcm; rate=16000; channels=1") == 16000
    assert parse_pcm_rate("audio/pcm;RATE=48000") == 48000
    assert parse_pcm_rate("audio/pcm") == 24000
    assert parse_pcm_rate(None) == 24000
    assert parse_pcm_rate("audio/pcm;rate=0") == 24000


async def test_gemini_tts_synth_success_and_rate_parsed() -> None:
    seen: list[httpx.Request] = []
    expected_pcm = b"\x01\x02" * 500

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            content=expected_pcm,
            headers={"Content-Type": "audio/pcm;rate=16000;channels=1"},
        )

    tts = _make_tts(handler)
    try:
        pcm = await tts.synth("Pulling up Kyoto now.")
    finally:
        await tts._http.aclose()

    assert pcm == expected_pcm
    assert tts.sample_rate == 16000
    assert len(seen) == 1
    req = seen[0]
    assert str(req.url) == TTS_URL
    assert req.headers["Authorization"] == "Bearer test-key"
    assert json.loads(req.content) == {
        "model": "google/gemini-3.8-flash-lite-tts",
        "input": "Pulling up Kyoto now.",
        "voice": "Kore",
        "response_format": "pcm",
    }


async def test_gemini_tts_synth_error_raises_tts_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            429,
            json={"error": {"message": "Rate limit exceeded"}},
        )

    tts = _make_tts(handler)
    try:
        with pytest.raises(TtsError) as exc_info:
            await tts.synth("Hello.")
    finally:
        await tts._http.aclose()

    assert exc_info.value.status == 429
    assert "429" in str(exc_info.value)
    assert "Rate limit exceeded" in str(exc_info.value)


# --- FillerCache -------------------------------------------------------------------------


async def test_filler_cache_warms_concurrently_skips_failures_and_serves_without_network() -> None:
    calls: list[str] = []
    in_flight = 0
    max_in_flight = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        body = json.loads(request.content)
        text = str(body["input"])
        calls.append(text)
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        await asyncio.sleep(0.01)
        in_flight -= 1
        if text == "Recalculating.":
            return httpx.Response(503, json={"error": {"message": "upstream busy"}})
        return httpx.Response(
            200,
            content=f"pcm:{text}".encode(),
            headers={"Content-Type": "audio/pcm;rate=24000;channels=1"},
        )

    tts = _make_tts(handler)
    cache = FillerCache(tts)
    try:
        await cache.warm()
        assert len(calls) == len(FILLER_PHRASES)
        assert max_in_flight > 1
        assert len(cache) == len(FILLER_PHRASES) - 1
        assert cache.get("Recalculating.") is None

        # Case-insensitive and punctuation-insensitive lookup makes zero network calls.
        calls_before = len(calls)
        assert cache.get("pulling up kyoto now!") == b"pcm:Pulling up Kyoto now."
        assert cache.get("HERE YOU GO") == b"pcm:Here you go."
        assert cache.get("  sketching day 1... ") == b"pcm:Sketching Day 1."
        assert cache.get("Pulling up Kyoto now for 4 days.") is None
        assert len(calls) == calls_before

        # StreamingSpeaker emits cached filler without hitting TTS.
        emitted: list[ServerMessage] = []

        async def emit(msg: ServerMessage) -> None:
            emitted.append(msg)

        speaker = StreamingSpeaker(emit, tts, cache)
        await speaker.speak("pulling up kyoto now!", "turn-filler")
        await speaker.wait_idle()
        assert len(calls) == calls_before
    finally:
        await tts._http.aclose()

    audio = [m for m in emitted if isinstance(m, AudioMsg)]
    assert len(audio) == 1
    assert base64.b64decode(audio[0].pcm_b64) == b"pcm:Pulling up Kyoto now."
    assert audio[0].last is True


# --- StreamingSpeaker --------------------------------------------------------------------


async def test_streaming_speaker_frames_seq_last_and_statuses() -> None:
    # 50,000 bytes at 24 kHz -> 3 frames: 24000, 24000, 2000.
    pcm_a = bytes(range(256)) * 195 + b"\xaa" * 80  # 50,000 bytes
    pcm_b = b"\x55" * 1000
    assert len(pcm_a) == 50000

    def handler(request: httpx.Request) -> httpx.Response:
        text = str(json.loads(request.content)["input"])
        data = pcm_a if text == "First sentence." else pcm_b
        return httpx.Response(
            200,
            content=data,
            headers={"Content-Type": "audio/pcm;rate=24000;channels=1"},
        )

    emitted: list[ServerMessage] = []

    async def emit(msg: ServerMessage) -> None:
        emitted.append(msg)

    tts = _make_tts(handler)
    try:
        speaker: Speaker = StreamingSpeaker(emit, tts)
        assert isinstance(speaker, StreamingSpeaker)
        await speaker.speak("First sentence. Second sentence.", "turn-1")
        await speaker.wait_idle()
    finally:
        await tts._http.aclose()

    assert isinstance(emitted[0], VoiceStatusMsg)
    assert emitted[0].state == "speaking"
    assert isinstance(emitted[-1], VoiceStatusMsg)
    assert emitted[-1].state == "idle"

    audio_msgs = [m for m in emitted if isinstance(m, AudioMsg)]
    assert len(audio_msgs) == 4  # 3 frames for sentence 1 + 1 frame for sentence 2
    assert [m.seq for m in audio_msgs] == [0, 1, 2, 3]
    assert all(m.turn_id == "turn-1" for m in audio_msgs)
    assert all(m.sample_rate == 24000 for m in audio_msgs)

    decoded_chunks = [base64.b64decode(m.pcm_b64) for m in audio_msgs]
    assert all(len(c) <= 24000 for c in decoded_chunks)
    assert [len(c) for c in decoded_chunks] == [24000, 24000, 2000, 1000]
    assert b"".join(decoded_chunks) == pcm_a + pcm_b

    assert [m.last for m in audio_msgs] == [False, False, False, True]
    # No extra status messages in between.
    statuses = [m.state for m in emitted if isinstance(m, VoiceStatusMsg)]
    assert statuses == ["speaking", "idle"]


async def test_streaming_speaker_preserves_order_with_pipelining() -> None:
    s1_started = asyncio.Event()
    s2_done = asyncio.Event()
    in_flight = 0
    max_in_flight = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, max_in_flight
        text = str(json.loads(request.content)["input"])
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            if text == "One.":
                s1_started.set()
                # Sentence 1 finishes AFTER sentence 2 finishes.
                await s2_done.wait()
                await asyncio.sleep(0.01)
            elif text == "Two.":
                await s1_started.wait()
                s2_done.set()
            else:
                await asyncio.sleep(0.005)
            return httpx.Response(
                200,
                content=f"AUDIO:{text}".encode(),
                headers={"Content-Type": "audio/pcm;rate=24000;channels=1"},
            )
        finally:
            in_flight -= 1

    emitted: list[ServerMessage] = []

    async def emit(msg: ServerMessage) -> None:
        emitted.append(msg)

    tts = _make_tts(handler)
    try:
        speaker = StreamingSpeaker(emit, tts)
        await speaker.speak("One. Two. Three. Four.", "turn-pipe")
        await speaker.wait_idle()
    finally:
        await tts._http.aclose()

    assert max_in_flight == 2
    audio = [base64.b64decode(m.pcm_b64) for m in emitted if isinstance(m, AudioMsg)]
    assert audio == [b"AUDIO:One.", b"AUDIO:Two.", b"AUDIO:Three.", b"AUDIO:Four."]
    seqs = [m.seq for m in emitted if isinstance(m, AudioMsg)]
    assert seqs == [0, 1, 2, 3]


async def test_streaming_speaker_stop_mid_stream_emits_nothing_more_and_is_fast() -> None:
    s1_emitted = asyncio.Event()
    s2_started = asyncio.Event()
    block_forever = asyncio.Event()

    async def handler(request: httpx.Request) -> httpx.Response:
        text = str(json.loads(request.content)["input"])
        if text == "First.":
            return httpx.Response(
                200,
                content=b"\x01\x02" * 100,
                headers={"Content-Type": "audio/pcm;rate=24000;channels=1"},
            )
        s2_started.set()
        await block_forever.wait()
        return httpx.Response(200, content=b"\x03\x04" * 100)  # pragma: no cover

    emitted: list[ServerMessage] = []

    async def emit(msg: ServerMessage) -> None:
        emitted.append(msg)
        if isinstance(msg, AudioMsg):
            s1_emitted.set()

    tts = _make_tts(handler)
    try:
        speaker = StreamingSpeaker(emit, tts)
        await speaker.speak("First. Second. Third.", "turn-barge")
        await asyncio.wait_for(s1_emitted.wait(), timeout=1.0)
        await asyncio.wait_for(s2_started.wait(), timeout=1.0)

        started = time.monotonic()
        await speaker.stop()
        elapsed_ms = (time.monotonic() - started) * 1000
        count_after_stop = len(emitted)

        await asyncio.sleep(0.03)
    finally:
        await tts._http.aclose()

    assert elapsed_ms < 50.0
    assert len(emitted) == count_after_stop
    assert isinstance(emitted[-1], VoiceStatusMsg)
    assert emitted[-1].state == "listening"
    audio = [m for m in emitted if isinstance(m, AudioMsg)]
    assert len(audio) == 1
    assert audio[0].turn_id == "turn-barge"
    assert audio[0].last is False


async def test_streaming_speaker_sentence_failure_emits_one_error_and_continues() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        text = str(json.loads(request.content)["input"])
        if text in {"Bad one.", "Bad two."}:
            return httpx.Response(500, json={"error": {"message": "synth boom"}})
        return httpx.Response(
            200,
            content=f"OK:{text}".encode(),
            headers={"Content-Type": "audio/pcm;rate=24000;channels=1"},
        )

    emitted: list[ServerMessage] = []

    async def emit(msg: ServerMessage) -> None:
        emitted.append(msg)

    tts = _make_tts(handler)
    try:
        speaker = StreamingSpeaker(emit, tts)
        await speaker.speak("Good one. Bad one. Bad two. Good two.", "turn-err")
        await speaker.wait_idle()
    finally:
        await tts._http.aclose()

    errors = [m for m in emitted if isinstance(m, ErrorMsg)]
    assert len(errors) == 1
    assert errors[0].message == TTS_ERROR_MESSAGE

    audio = [m for m in emitted if isinstance(m, AudioMsg)]
    assert [base64.b64decode(m.pcm_b64) for m in audio] == [b"OK:Good one.", b"OK:Good two."]
    assert [m.seq for m in audio] == [0, 1]
    assert [m.last for m in audio] == [False, True]
    statuses = [m.state for m in emitted if isinstance(m, VoiceStatusMsg)]
    assert statuses == ["speaking", "idle"]


async def test_streaming_speaker_new_turn_drops_old_turn() -> None:
    old_s1_started = asyncio.Event()
    old_block = asyncio.Event()
    requested: list[str] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        text = str(json.loads(request.content)["input"])
        requested.append(text)
        if text == "Old one.":
            old_s1_started.set()
            await old_block.wait()
        return httpx.Response(
            200,
            content=f"PCM:{text}".encode(),
            headers={"Content-Type": "audio/pcm;rate=24000;channels=1"},
        )

    emitted: list[ServerMessage] = []

    async def emit(msg: ServerMessage) -> None:
        emitted.append(msg)

    tts = _make_tts(handler)
    try:
        speaker = StreamingSpeaker(emit, tts)
        await speaker.speak("Old one. Old two. Old three.", "turn-old")
        await asyncio.wait_for(old_s1_started.wait(), timeout=1.0)

        await speaker.speak("New one. New two.", "turn-new")
        await speaker.wait_idle()
    finally:
        await tts._http.aclose()

    audio = [m for m in emitted if isinstance(m, AudioMsg)]
    assert all(m.turn_id == "turn-new" for m in audio)
    assert [base64.b64decode(m.pcm_b64) for m in audio] == [b"PCM:New one.", b"PCM:New two."]
    assert [m.seq for m in audio] == [0, 1]
    assert [m.last for m in audio] == [False, True]
    assert "Old three." not in requested
    statuses = [m.state for m in emitted if isinstance(m, VoiceStatusMsg)]
    assert statuses == ["speaking", "idle"]


async def test_streaming_speaker_trailing_failure_still_closes_turn() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        text = str(json.loads(request.content)["input"])
        if text == "Second.":
            return httpx.Response(502, text="Bad Gateway")
        return httpx.Response(
            200,
            content=b"PCM1",
            headers={"Content-Type": "audio/pcm;rate=24000;channels=1"},
        )

    emitted: list[ServerMessage] = []

    async def emit(msg: ServerMessage) -> None:
        emitted.append(msg)

    tts = _make_tts(handler)
    try:
        speaker = StreamingSpeaker(emit, tts)
        await speaker.speak("First. Second.", "turn-tail-fail")
        await speaker.wait_idle()
    finally:
        await tts._http.aclose()

    errors = [m for m in emitted if isinstance(m, ErrorMsg)]
    assert len(errors) == 1
    assert errors[0].message == TTS_ERROR_MESSAGE

    audio = [m for m in emitted if isinstance(m, AudioMsg)]
    assert [m.seq for m in audio] == [0, 1]
    assert b"".join(base64.b64decode(m.pcm_b64) for m in audio) == b"PCM1"
    assert [m.last for m in audio] == [False, True]
    statuses = [m.state for m in emitted if isinstance(m, VoiceStatusMsg)]
    assert statuses == ["speaking", "idle"]


# --- One turn's status: no idle between the filler and the reply -------------------------


class _FakeTts:
    sample_rate = 24000

    async def synth(self, text: str) -> bytes:
        await asyncio.sleep(0)
        return b"\x01" * 100


def _trace(wire: Wire) -> list[str]:
    out: list[str] = []
    for m in wire.all:
        if isinstance(m, VoiceStatusMsg):
            out.append(m.state)
        elif isinstance(m, AudioMsg):
            out.append("last" if m.last else "frame")
    return out


async def test_a_held_turn_stays_speaking_between_the_filler_and_the_reply() -> None:
    emitted: list[ServerMessage] = []

    async def emit(msg: ServerMessage) -> None:
        emitted.append(msg)

    speaker = StreamingSpeaker(emit, _FakeTts())
    speaker.hold("t1")
    await speaker.speak("Comparing those two.", "t1")
    await speaker.wait_idle()  # the filler is out; the model is still thinking
    await speaker.speak("Okazaki is calmer.", "t1")
    await speaker.drain("t1")

    statuses = [m.state for m in emitted if isinstance(m, VoiceStatusMsg)]
    assert statuses == ["speaking"]  # the owner of the turn emits the final idle
    audio = [m for m in emitted if isinstance(m, AudioMsg)]
    assert [m.seq for m in audio] == list(range(len(audio)))
    assert audio[-1].last is True

    speaker.hold("t2")
    await speaker.speak("Next turn.", "t2")
    await speaker.drain("t2")
    assert [m.state for m in emitted if isinstance(m, VoiceStatusMsg)] == ["speaking", "speaking"]


class _FillerThenReply:
    """A brain that says a filler, thinks for a while, then says the reply."""

    async def turn(self, text: str, ops: StageOps, turn_id: str) -> None:
        await ops.say("Comparing those two.")
        await asyncio.sleep(0.05)
        await ops.say("Okazaki is calmer. Nakagyo is closer to the station.")


def _controller(wire: Wire, speaker: StreamingSpeaker) -> StageControllerImpl:
    return StageControllerImpl(
        USER,
        FakeStore(),
        wire.emit,
        wire.publish,
        itinerary=FeasibilityItinerary(),
        brain=_FillerThenReply(),
        transcriber=_NoTranscriber(),
        trip_saver=FakeSaver(),
        speaker=speaker,
    )


class _NoTranscriber:
    async def transcribe(self, audio: bytes, mime: str) -> str:
        return ""


async def test_the_turns_final_idle_follows_its_last_audio_frame() -> None:
    wire = Wire()
    controller = _controller(wire, StreamingSpeaker(wire.emit, _FakeTts()))
    await controller.handle(TextTurnMsg(text="compare one and two"))
    await controller.wait_turn()

    trace = _trace(wire)
    trace = trace[trace.index("thinking") :]
    assert trace.count("idle") == 1 and trace[-1] == "idle"
    assert trace[-2] == "last"  # the last frame of the turn is out before the idle
    assert trace.index("speaking") < trace.index("frame")
    # Nothing but audio frames between "speaking" and the final idle (no idle in the gap).
    middle = trace[trace.index("speaking") + 1 : -1]
    assert set(middle) <= {"frame", "last", "speaking"}


async def test_barge_in_goes_straight_to_listening() -> None:
    wire = Wire()
    speaker = StreamingSpeaker(wire.emit, _FakeTts())
    controller = _controller(wire, speaker)
    await controller.handle(TextTurnMsg(text="compare one and two"))
    await asyncio.sleep(0.01)
    wire.clear()
    await controller.handle(BargeInMsg())
    await controller.wait_turn()
    states = [m.state for m in wire.all if isinstance(m, VoiceStatusMsg)]
    assert states[0] == "listening"
    assert "idle" not in states
