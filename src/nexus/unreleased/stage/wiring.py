"""Build the Stage demo's real controllers from the app's settings and web runtime.

Called from the stage router's lifespan (``api._lifespan``) when ``STAGE_DEMO_ENABLED`` is on.
Every part is optional and degrades on its own: no LLM key gives the offline router, no
OpenRouter key gives text-only (no speech-to-text, no spoken replies), no Routes gives the
distance estimate for transit legs.
"""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from langchain_core.language_models import BaseChatModel

from nexus.domain.ledger import UserId
from nexus.infra.http import timed_client
from nexus.infra.llm.factory import LlmNotConfigured, build_chat_models
from nexus.infra.speech.openrouter import OpenRouterSpeech
from nexus.settings import Settings
from nexus.unreleased.stage.brain import make_brain_factory, make_sources
from nexus.unreleased.stage.controller import Transcriber, make_controller_factory
from nexus.unreleased.stage.ops import Speaker
from nexus.unreleased.stage.ports import ControllerFactory, Emit
from nexus.unreleased.stage.spend import SpeechSpend
from nexus.unreleased.stage.trip_saver import UowTripSaver
from nexus.unreleased.stage.trips_source import UowTripSource
from nexus.unreleased.stage.voice import (
    FillerCache,
    GeminiTts,
    OpenRouterTranscriber,
    StreamingSpeaker,
)

if TYPE_CHECKING:
    from nexus.channels.web.security import WebRuntime

log = logging.getLogger(__name__)


def _model(settings: Settings) -> BaseChatModel | None:
    try:
        return build_chat_models(settings).primary
    except LlmNotConfigured:
        log.warning("stage demo: no LLM configured; the offline router answers every turn")
        return None


@asynccontextmanager
async def stage_controllers(
    settings: Settings,
    web: "WebRuntime | None",
    *,
    speech_spend: SpeechSpend | None = None,
) -> AsyncIterator[ControllerFactory]:
    """The demo's controller factory, holding its HTTP client and filler warm-up for the
    app's lifetime."""
    key = settings.openrouter_api_key
    async with timed_client() as http:
        transcriber: Transcriber | None = None
        speaker_factory = None
        warming: asyncio.Task[None] | None = None
        stt_cap = None
        if key is not None:
            secret = key.get_secret_value()
            speech = OpenRouterSpeech(http, secret, settings.stt_model, settings.stt_fallback_model)
            transcriber = OpenRouterTranscriber(speech)
            stt_cap = settings.stage_stt_daily_cap_usd
            tts = GeminiTts(
                http,
                secret,
                settings.stage_tts_model,
                settings.stage_tts_voice,
                settings.stage_tts_url,
            )
            fillers = FillerCache(tts)
            if settings.stage_tts_daily_cap_usd > 0:
                warming = asyncio.create_task(_warm(fillers))

            def speaker_factory(user_id: UserId, emit: Emit) -> Speaker:
                return StreamingSpeaker(
                    emit,
                    tts,
                    fillers,
                    user_id=user_id,
                    speech_spend=speech_spend,
                    daily_cap_usd=settings.stage_tts_daily_cap_usd,
                )
        else:
            log.warning("stage demo: OPENROUTER_API_KEY not set; voice is off (text only)")

        places = web.places if web else None
        routes = web.routes if web else None
        ideas = web.ideas if web else None
        trips = UowTripSource(web.uow) if web else None
        factory = make_controller_factory(
            brain_factory=make_brain_factory(
                _model(settings), make_sources(places, routes, ideas, trips), routes
            ),
            transcriber=transcriber,
            trip_saver=UowTripSaver(web.uow, clock=web.clock) if web else None,
            speaker_factory=speaker_factory,
            speech_spend=speech_spend,
            stt_daily_cap_usd=stt_cap,
        )
        try:
            yield factory
        finally:
            if warming is not None:
                warming.cancel()


async def _warm(fillers: FillerCache) -> None:
    """Synthesise the filler lines in the background; until then a filler is just skipped."""
    try:
        await fillers.warm()
        log.info("stage demo: filler audio ready")
    except Exception:
        log.warning("stage demo: filler warm-up failed", exc_info=True)
