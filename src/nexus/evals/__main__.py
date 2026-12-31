"""Score models on the evaluation set.

    OPENROUTER_API_KEY=... EVAL_DATABASE_URL=postgresql://user:pass@host/postgres \\
      python -m nexus.evals --model deepseek/deepseek-chat --model google/gemini-2.5-flash

Each run creates a throwaway database on EVAL_DATABASE_URL's server (the user must
be allowed to CREATE DATABASE), migrates it, and drops it afterwards. Results go
to eval-results/ as JSON and Markdown. The key is read from the environment and
never printed. Every case uses made-up data only.

    python -m nexus.evals ... --repeat 3            # every case 3 times: pass rates, flaky cases
    python -m nexus.evals compare main.json branch.json   # two result files, side by side
    python -m nexus.evals --area views --dry-run   # list the view cases; no model or keys
    python -m nexus.evals --area views --model ... --repeat 3   # how well turns open views

The Stage (ADR 0007) has its own area: pointing, spoken edits and fast paths on a made-up trip.
It needs no database, only OPENROUTER_API_KEY and the app's own LLM settings (the model the Stage
uses; --model overrides it).

    python -m nexus.evals --area stage --dry-run   # list the Stage cases; no model or keys
    python -m nexus.evals --area stage --repeat 3  # accuracy, fast-path coverage, latencies

The block choice for spaces (ADR 0009) has its own area, like the Stage: the composer alone on
about fifty made-up requests. It needs no database, only OPENROUTER_API_KEY and --model.

    python -m nexus.evals --area spaces --dry-run   # list the cases; no model or keys
    python -m nexus.evals --area spaces --model <id> --repeat 3   # the five gates, per round

Web search (the web_search tool) is canned by default: offline, free, the same every time.

    python -m nexus.evals ... --area web --live-web   # the real web; needs TAVILY_API_KEY
"""

import argparse
import asyncio
import json
import os
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import asyncpg
import httpx
from alembic import command
from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from nexus.agent.space_composer import SpaceComposer
from nexus.agent.space_suggestions import SpaceSuggester
from nexus.evals import (
    space_cases,
    space_metrics,
    space_suggestion_cases,
    space_suggestion_metrics,
    stage_cases,
    stage_run,
)
from nexus.evals.cases import CASES, Case
from nexus.evals.compare import main as compare_main
from nexus.evals.live_web import live_lookup, live_settings
from nexus.evals.memory_cases import MEMORY_CASES
from nexus.evals.open_page_cases import OPEN_PAGE_CASES
from nexus.evals.page_cases import PAGE_CASES
from nexus.evals.promise_cases import PROMISE_CASES
from nexus.evals.runner import CaseResult, Pricing, Summary, TurnLog, run_cases
from nexus.evals.space_tool_cases import SPACE_CASES
from nexus.evals.view_cases import LABELS, VIEW_CASES, expected_views
from nexus.infra.db.engine import make_engine
from nexus.infra.db.migrations import alembic_config
from nexus.infra.llm.factory import build_chat_models
from nexus.infra.speech.openrouter import OpenRouterSpeech
from nexus.settings import DEFAULT_STT_FALLBACK_MODEL, DEFAULT_STT_MODEL, get_settings
from nexus.unreleased.stage.wiring import _model as stage_model

OPENROUTER = "https://openrouter.ai/api/v1"
STAGE_AREA = "stage"  # not a ``Case`` area: it runs on in-memory parts (``stage_run``)
SUGGESTIONS_AREA = "space_suggestions"  # likewise: ``space_suggestion_metrics``
SPACES_AREA = "spaces"  # not a ``Case`` area: the composer on a model alone (``space_metrics``)
# --reasoning, as OpenRouter's reasoning setting for the main model.
REASONING: dict[str, dict[str, object] | None] = {
    "default": None,
    "on": {"enabled": True},
    "off": {"enabled": False},
    "low": {"effort": "low"},
}


def openrouter_model(
    name: str,
    api_key: str,
    timeout: float = 90.0,
    providers: list[str] | None = None,
    *,
    reasoning: dict[str, object] | None = None,
) -> BaseChatModel:
    """``reasoning``: OpenRouter's reasoning setting; None leaves the model's default."""
    routing: dict[str, object] = (
        {"provider": {"order": providers, "only": providers, "require_parameters": True}}
        if providers
        else {}
    )
    if reasoning is not None:
        routing["reasoning"] = reasoning
    return ChatOpenAI(
        model=name,
        api_key=SecretStr(api_key),
        base_url=OPENROUTER,
        temperature=0.0,
        timeout=timeout,
        max_retries=2,
        default_headers={"X-Title": "Nexus Prime evals"},
        extra_body=routing or None,
    )


async def pricing(models: list[str]) -> dict[str, Pricing]:
    """Per-token prices from OpenRouter's public model list; empty if unreachable."""
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(f"{OPENROUTER}/models")
            response.raise_for_status()
    except httpx.HTTPError:
        return {}
    found: dict[str, Pricing] = {}
    for item in response.json().get("data", []):
        if item.get("id") in models and item.get("pricing"):
            p = item["pricing"]
            try:
                cached = Decimal(p["input_cache_read"])
            except (KeyError, TypeError, ArithmeticError):  # not listed for this model
                cached = None
            found[item["id"]] = Pricing(Decimal(p["prompt"]), Decimal(p["completion"]), cached)
    return found


@asynccontextmanager
async def throwaway_database(admin_url: str) -> AsyncIterator[str]:
    admin = make_url(admin_url).set(drivername="postgresql")
    name = f"nexus_eval_{uuid.uuid4().hex[:10]}"
    dsn = admin.render_as_string(hide_password=False)
    conn = await asyncpg.connect(dsn)
    try:
        await conn.execute(f'CREATE DATABASE "{name}"')
    finally:
        await conn.close()
    try:
        url = admin.set(drivername="postgresql+asyncpg", database=name)
        yield url.render_as_string(hide_password=False)
    finally:
        conn = await asyncpg.connect(dsn)
        try:
            await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        finally:
            await conn.close()


def _rounds(text: str) -> int:
    n = int(text)
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def _results_json(summary: Summary) -> str:
    """One entry per case as ever for a single round; with repeats, the runs and the
    per-case rates, flaky and always-failing cases, and passes per round."""
    if summary.repeat == 1:
        return json.dumps([_as_json(r) for r in summary.results], indent=2, default=str)
    runs = [_as_json(r, rounds=True) for r in summary.results]
    return json.dumps({**summary.stats(), "runs": runs}, indent=2, default=str)


def _pick(ids: list[str], areas: list[str]) -> list[Case]:
    cases = [
        c
        for c in (
            *CASES,
            *MEMORY_CASES,
            *PAGE_CASES,
            *OPEN_PAGE_CASES,
            *PROMISE_CASES,
            *SPACE_CASES,
            *VIEW_CASES,
        )
        if (not ids or any(c.id.startswith(i) for i in ids)) and (not areas or c.area in areas)
    ]
    if not cases:
        sys.exit("no cases match")
    return cases


def _view_fields(result: CaseResult, n: int, turn: TurnLog) -> dict[str, object]:
    """What the view figures need of a turn, for the results file (``view_metrics.from_json``);
    nothing for a case with no view label."""
    labelled = LABELS.get(result.case.id)
    if labelled is None:
        return {}
    wanted = expected_views(labelled)[n]
    return {
        "views": turn.views,
        "expected_views": None if wanted is None else sorted(wanted),
        "follow_up": n > 0,
        "distractor": labelled.distractor,
    }


def _listing(cases: list[Case]) -> str:
    """The selected cases, one a line with the views each turn expects, for --dry-run."""
    lines = []
    for case in cases:
        labelled = LABELS.get(case.id)
        wanted = expected_views(labelled) if labelled else [None] * len(case.turns)
        parts = []
        for turn, views in zip(case.turns, wanted, strict=True):
            shown = "unscored" if views is None else ", ".join(sorted(views)) or "none"
            parts.append(f"{turn.text!r} -> {shown}")
        lines.append(f"{case.id} [{case.area}]: " + " | ".join(parts))
    lines.append(f"{len(cases)} cases")
    return "\n".join(lines)


def _as_json(result: CaseResult, *, rounds: bool = False) -> dict[str, object]:
    return {
        **({"round": result.round_no} if rounds else {}),
        "id": result.case.id,
        "area": result.case.area,
        "target": result.case.target,
        "passed": result.passed,
        "failures": result.failures,
        "error": result.error,
        "turns": [
            {
                "text": t.text,
                "replies": t.replies,
                "calls": [{"tool": n, "args": a} for n, a in t.calls],
                "confirmations": t.confirmations,
                "seconds": round(t.seconds, 2),
                "input_tokens": t.input_tokens,
                "output_tokens": t.output_tokens,
                "cached_tokens": t.cached_tokens,
                "memory_input_tokens": t.memory_input_tokens,
                "memory_output_tokens": t.memory_output_tokens,
                "memory_failed": t.memory_failed,
                **_view_fields(result, n, t),
            }
            for n, t in enumerate(result.turns)
        ],
    }


async def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["compare"]:
        return compare_main(argv[1:])
    areas = sorted(
        {
            c.area
            for c in (
                *CASES,
                *MEMORY_CASES,
                *PAGE_CASES,
                *OPEN_PAGE_CASES,
                *PROMISE_CASES,
                *SPACE_CASES,
                *VIEW_CASES,
            )
        }
        | {STAGE_AREA, SPACES_AREA, SUGGESTIONS_AREA}
    )
    parser = argparse.ArgumentParser(
        prog="python -m nexus.evals",
        description=__doc__,
        epilog="areas: " + ", ".join(areas),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--model", action="append", default=[], help="OpenRouter model id")
    parser.add_argument("--case", action="append", default=[], help="case id or id prefix")
    parser.add_argument(
        "--area",
        action="append",
        default=[],
        help="only this area (repeatable); see the list below",
    )
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument(
        "--repeat",
        type=_rounds,
        default=1,
        metavar="N",
        help="run every selected case N times, each from a fresh seed, and report pass rates, "
        "flaky and always-failing cases (default 1)",
    )
    parser.add_argument(
        "--vision-model", help="another model for receipt photos (default: each --model)"
    )
    parser.add_argument(
        "--memory-model", help="another model for the memory writer (default: each --model)"
    )
    parser.add_argument(
        "--stt-model",
        default=os.environ.get("STT_MODEL", DEFAULT_STT_MODEL),
        help="the speech model that hears the voice-* cases' clips, as STT_MODEL",
    )
    parser.add_argument("--out", default="eval-results")
    parser.add_argument(
        "--providers",
        default="",
        help="OpenRouter provider slugs for the main model, comma separated, as "
        "OPENROUTER_PROVIDERS (default: OpenRouter picks)",
    )
    parser.add_argument(
        "--reasoning",
        choices=list(REASONING),
        default="default",
        help="the main model's reasoning, as CHAT_REASONING (default: the model's own)",
    )
    parser.add_argument(
        "--live-web",
        action="store_true",
        help="search the real web, as the app does (needs TAVILY_API_KEY; about one search "
        "credit per web case, counted from zero each run). The web cases run on the real "
        "time, so 'today' is the day the web is on (the other cases stay on 28 September "
        "2026). Default: a canned answer citing one made-up page",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="list the selected cases and the views each turn expects, then stop (no model, "
        "database or keys needed)",
    )
    args = parser.parse_args(argv)
    if STAGE_AREA in args.area:
        if len(args.area) > 1:
            parser.error("--area stage can't be combined with another area")
        return await _stage(args)
    if SPACES_AREA in args.area:
        if len(args.area) > 1:
            parser.error("--area spaces can't be combined with another area")
        return await _spaces(args)
    if SUGGESTIONS_AREA in args.area:
        if len(args.area) > 1:
            parser.error("--area space_suggestions can't be combined with another area")
        return await _suggestions(args)
    if args.dry_run:
        print(_listing(_pick(args.case, args.area)))
        return 0
    if not args.model:
        parser.error("--model is required")
    reasoning = REASONING[args.reasoning]

    api_key = os.environ.get("OPENROUTER_API_KEY")
    admin_url = os.environ.get("EVAL_DATABASE_URL") or os.environ.get("TEST_DATABASE_URL")
    if not api_key:
        sys.exit("OPENROUTER_API_KEY is not set")
    live = live_settings(api_key, args.model[0]) if args.live_web else None
    if not admin_url:
        sys.exit("EVAL_DATABASE_URL is not set")

    cases = _pick(args.case, args.area)
    prices = await pricing([*args.model, *([args.memory_model] if args.memory_model else [])])
    out = Path(args.out)
    await asyncio.to_thread(out.mkdir, parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    summaries: list[Summary] = []
    stride = max(10_000, len(cases) * args.repeat)  # telegram ids per model

    # The real speech model, as in production (the voice-* cases play clips through it).
    http = httpx.AsyncClient()
    stt = OpenRouterSpeech(
        http, api_key, args.stt_model, os.environ.get("STT_FALLBACK_MODEL")
        or DEFAULT_STT_FALLBACK_MODEL,
    )  # fmt: skip

    async with AsyncExitStack() as stack, throwaway_database(admin_url) as url:
        await asyncio.to_thread(_migrate, url)
        engine = make_engine(url)
        try:
            lookup = await live_lookup(live, engine, stack) if live is not None else None
            for offset, name in enumerate(args.model):
                providers = [p.strip() for p in args.providers.split(",") if p.strip()]
                model = openrouter_model(
                    name, api_key, providers=providers or None, reasoning=reasoning
                )
                rounds = f" x {args.repeat} rounds" if args.repeat > 1 else ""
                print(f"{name}: {len(cases)} cases{rounds}", flush=True)

                def progress(result: CaseResult) -> None:
                    mark = "." if result.passed else "F"
                    print(mark, end="", flush=True)

                results = await run_cases(
                    engine,
                    _always(model),
                    cases,
                    concurrency=args.concurrency,
                    first_telegram_id=1_000_000 + offset * stride,
                    on_result=progress,
                    vision=openrouter_model(args.vision_model, api_key)
                    if args.vision_model
                    else None,
                    memory=openrouter_model(args.memory_model, api_key)
                    if args.memory_model
                    else None,
                    speech=stt,
                    repeat=args.repeat,
                    lookup=lookup,
                    # A live search sees today's web: its cases run on today's clock.
                    now=datetime.now(UTC) if lookup is not None else None,
                )
                print(flush=True)
                label = name
                if args.vision_model:
                    label += f" + {args.vision_model} (photos)"
                if args.memory_model:
                    label += f" + {args.memory_model} (memory)"
                if reasoning is not None:
                    label += f", reasoning {args.reasoning}"
                memory_price = prices.get(args.memory_model) if args.memory_model else None
                summary = Summary(label, results, prices.get(name), memory_price)
                summaries.append(summary)
                safe = name.replace("/", "_").replace(":", "_")
                await _write(
                    out / f"{stamp}-{safe}.json",
                    _results_json(summary),
                )
                print(f"{name}: {summary.passed}/{len(results)} passed", flush=True)
        finally:
            await engine.dispose()
            await http.aclose()

    report = "\n\n".join(s.markdown() for s in summaries)
    await _write(out / f"{stamp}-report.md", report + "\n")
    print(report)
    return 0


async def _stage(args: argparse.Namespace) -> int:
    """``--area stage``: list the cases, or run them (no database needed)."""
    chosen = stage_cases.pick(args.case)
    if not chosen:
        sys.exit("no cases match")
    if args.dry_run:
        print("\n".join([*map(stage_cases.describe, chosen), f"{len(chosen)} cases"]))
        return 0
    settings = get_settings()
    if args.model:
        key = os.environ.get("OPENROUTER_API_KEY")
        if not key:
            sys.exit("OPENROUTER_API_KEY is not set")
        model: BaseChatModel | None = openrouter_model(args.model[0], key)
        label = args.model[0]
    else:
        model = stage_model(settings)
        label = build_chat_models(settings).description if model is not None else ""
    if model is None:
        sys.exit("no LLM is configured for the Stage (see LLM_PROVIDER and its key)")
    return await stage_run.main(
        chosen,
        settings=settings,
        model=model,
        model_label=label,
        repeat=args.repeat,
        concurrency=args.concurrency,
        out=Path(args.out),
    )


async def _spaces(args: argparse.Namespace) -> int:
    """``--area spaces``: list the block-choice cases, or run them (no database needed)."""
    chosen = space_cases.pick(args.case)
    if not chosen:
        sys.exit("no cases match")
    if args.dry_run:
        print("\n".join([*map(space_cases.describe, chosen), f"{len(chosen)} cases"]))
        return 0
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        sys.exit("OPENROUTER_API_KEY is not set")
    if not args.model:
        sys.exit("--model is required: an OpenRouter model id, such as the production one")
    providers = [p.strip() for p in args.providers.split(",") if p.strip()]
    model = openrouter_model(
        args.model[0], key, providers=providers or None, reasoning=REASONING[args.reasoning]
    )
    return await space_metrics.main(
        chosen,
        composer=SpaceComposer(model),
        model_label=args.model[0],
        repeat=args.repeat,
        concurrency=args.concurrency,
        out=Path(args.out),
    )


async def _suggestions(args: argparse.Namespace) -> int:
    """``--area space_suggestions``: list the cases, or run them (no database needed)."""
    chosen = space_suggestion_cases.pick(args.case)
    if not chosen:
        sys.exit("no cases match")
    if args.dry_run:
        print("\n".join([*map(space_suggestion_cases.describe, chosen), f"{len(chosen)} cases"]))
        return 0
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        sys.exit("OPENROUTER_API_KEY is not set")
    if not args.model:
        sys.exit("--model is required: an OpenRouter model id, such as the production one")
    providers = [p.strip() for p in args.providers.split(",") if p.strip()]
    # As the app runs it (``build_space_suggester``): thinking a little, unless --reasoning says
    # otherwise.
    reasoning = REASONING["low" if args.reasoning == "default" else args.reasoning]
    model = openrouter_model(args.model[0], key, providers=providers or None, reasoning=reasoning)
    found = (await pricing(args.model[:1])).get(args.model[0])
    return await space_suggestion_metrics.main(
        chosen,
        suggester=SpaceSuggester(model),
        model_label=args.model[0],
        repeat=args.repeat,
        concurrency=args.concurrency,
        out=Path(args.out),
        prices=(found.prompt, found.completion) if found else None,
    )


def _always(model: BaseChatModel) -> Callable[[Case], BaseChatModel]:
    def model_for(_case: Case) -> BaseChatModel:
        return model

    return model_for


async def _write(path: Path, text: str) -> None:
    await asyncio.to_thread(path.write_text, text)


def _migrate(url: str) -> None:
    config = alembic_config(url)
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
