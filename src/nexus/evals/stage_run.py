"""Run the Stage cases (``--area stage``) and report the ADR 0007 figures.

No database: the Stage runs over in-memory parts (``stage_rig``). Pointing and fast-path cases
run with a stub model (their highlight and answers come before any model call, and a call that
does happen is counted); edit cases run on the Stage's own model (``wiring._model``, as the app
builds it) and are graded on the itinerary they leave. The ~10 audio cases are run alone, one
at a time, through the real text-to-speech (``GeminiTts`` on OpenRouter, the ``stage_tts_*``
settings), with the filler lines warmed into the cache first as the app does at start-up.
"""

import asyncio
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import httpx
from langchain_core.language_models import BaseChatModel

from nexus.evals import stage_cases as cases_mod
from nexus.evals import stage_metrics as metrics
from nexus.evals.stage_cases import EditCase, FastCase, PointCase, StageCase
from nexus.evals.stage_rig import SpeakerFactory, StageRig, StubModel
from nexus.evals.stage_score import score
from nexus.settings import Settings
from nexus.unreleased.stage.ports import Emit
from nexus.unreleased.stage.voice import FILLER_PHRASES, FillerCache, GeminiTts, StreamingSpeaker


async def run_case(
    case: StageCase,
    round_no: int,
    model: BaseChatModel,
    speaker_factory: SpeakerFactory | None = None,
    cached: frozenset[str] = frozenset(),
) -> metrics.CaseRun:
    """One case on a fresh Stage: set the scene, say the utterance, grade the turn."""
    audio = speaker_factory is not None
    rig = StageRig(model if isinstance(case, EditCase) else StubModel(), speaker_factory, cached)
    try:
        if isinstance(case, FastCase):
            await rig.stage(case.screen)
            for earlier in case.before:
                await rig.say(earlier)
        elif isinstance(case, PointCase):
            await rig.stage(case.screen, case.day, case.selected)
        else:
            await rig.stage("itinerary", case.day, case.selected)
        turn = await rig.say(case.say)
    except Exception as exc:
        return metrics.CaseRun(
            case.id, case.kind, round_no, False, (), 0, 0.0, None, None, None, audio, (), (),
            error=f"{type(exc).__name__}: {exc}",
        )  # fmt: skip
    finally:
        await rig.close()
    failures = score(case, turn)
    return metrics.CaseRun(
        case.id,
        case.kind,
        round_no,
        not failures,
        tuple(failures),
        turn.model_calls,
        turn.seconds,
        turn.highlight_s,
        turn.first_audio_s if audio else None,
        turn.filler_first,
        audio,
        tuple(turn.targeted),
        tuple(turn.said),
    )


async def run_rounds(
    cases: Sequence[StageCase],
    model: BaseChatModel,
    *,
    repeat: int,
    concurrency: int,
    speaker_factory: SpeakerFactory | None,
    cached: frozenset[str],
) -> list[metrics.CaseRun]:
    """Every case ``repeat`` times. Per round: pointing and fast cases one at a time (nothing
    slow in them), the edits ``concurrency`` at a time, then the audio cases alone."""
    runs: list[metrics.CaseRun] = []
    gate = asyncio.Semaphore(max(1, concurrency))

    async def edit(case: StageCase, n: int) -> metrics.CaseRun:
        async with gate:
            return await run_case(case, n, model)

    def mark(run: metrics.CaseRun) -> metrics.CaseRun:
        print("." if run.passed else "F", end="", flush=True)
        return run

    real_audio = speaker_factory is not None
    for n in range(1, repeat + 1):
        spoken = [c for c in cases if real_audio and c.id in cases_mod.AUDIO]
        plain = [c for c in cases if c not in spoken]
        for quick in (c for c in plain if not isinstance(c, EditCase)):
            runs.append(mark(await run_case(quick, n, model)))
        runs += [
            mark(r)
            for r in await asyncio.gather(*(edit(c, n) for c in plain if isinstance(c, EditCase)))
        ]
        for case in spoken:
            runs.append(mark(await run_case(case, n, model, speaker_factory, cached)))
    print(flush=True)
    return runs


async def main(
    cases: list[StageCase],
    *,
    settings: Settings,
    model: BaseChatModel,
    model_label: str,
    repeat: int,
    concurrency: int,
    out: Path,
) -> int:
    key = settings.openrouter_api_key
    notes = [
        "Pointing and fast cases run with a stub model; edits run on the model above.",
        f"Edits ran {concurrency} at a time; the audio cases ran alone, one at a time.",
    ]
    http = httpx.AsyncClient()
    speaker_factory: SpeakerFactory | None = None
    cached: frozenset[str] = frozenset()
    speech = "text-to-speech not measured (no OPENROUTER_API_KEY)"
    try:
        if key is not None:
            tts = GeminiTts(
                http,
                key.get_secret_value(),
                settings.stage_tts_model,
                settings.stage_tts_voice,
                settings.stage_tts_url,
            )
            fillers = FillerCache(tts)
            await fillers.warm()
            cached = frozenset(p for p in FILLER_PHRASES if fillers.get(p) is not None)

            def make_speaker(emit: Emit) -> StreamingSpeaker:
                return StreamingSpeaker(emit, tts, fillers)

            speaker_factory = make_speaker
            speech = (
                f"{settings.stage_tts_model} (voice {settings.stage_tts_voice}), "
                f"{len(cached)} of {len(FILLER_PHRASES)} fillers cached"
            )
        print(f"{model_label}: {len(cases)} cases x {repeat}; speech {speech}", flush=True)
        runs = await run_rounds(
            cases,
            model,
            repeat=repeat,
            concurrency=concurrency,
            speaker_factory=speaker_factory,
            cached=cached,
        )
    finally:
        await http.aclose()
    report = metrics.markdown(runs, model_label, speech, repeat, notes)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    safe = model_label.replace("/", "_").replace(":", "_").replace(" ", "_")
    await asyncio.to_thread(out.mkdir, parents=True, exist_ok=True)
    payload = {
        "area": "stage",
        "model": model_label,
        "speech": speech,
        "repeat": repeat,
        "verdicts": [
            {"name": v.name, "got": v.got, "want": v.want, "ok": v.ok}
            for v in metrics.verdicts(runs)
        ],
        "runs": [r.as_json() for r in runs],
    }
    await asyncio.to_thread(
        (out / f"{stamp}-stage-{safe}.json").write_text, json.dumps(payload, indent=2)
    )
    await asyncio.to_thread((out / f"{stamp}-stage-report.md").write_text, report + "\n")
    print(report)
    return 0
