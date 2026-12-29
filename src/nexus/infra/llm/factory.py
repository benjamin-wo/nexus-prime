import re
from dataclasses import dataclass
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from nexus.infra.llm.usage import COST_CALLBACK
from nexus.settings import LlmProvider, Settings

OPENROUTER_URL = "https://openrouter.ai/api/v1"
# Asks OpenRouter to put the call's cost (US dollars) and token counts in its reply.
OPENROUTER_USAGE: dict[str, Any] = {"usage": {"include": True}}

# Gemini 3.x Flash models reject temperature/top_p/top_k with a 400; they take
# thinking_level instead.
_NO_SAMPLING_PARAMS = frozenset({"gemini-3.5-flash-lite", "gemini-3.6-flash", "gemini-3.7-flash"})


class LlmNotConfigured(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ChatModels:
    """The agent's model plus fallbacks, tried in order, and a vision model."""

    primary: BaseChatModel
    fallbacks: tuple[BaseChatModel, ...]
    # None when no Gemini key is configured: receipt photos are then unavailable.
    vision: BaseChatModel | None
    description: str


def _gemini_kwargs(model: str) -> dict[str, Any]:
    name = re.sub(r"-\d{3}$", "", model.lower().rsplit("/", 1)[-1])
    return {"thinking_level": "low"} if name in _NO_SAMPLING_PARAMS else {"temperature": 0.0}


def _gemini(settings: Settings, model: str) -> BaseChatModel:
    if settings.gemini_api_key is None:
        raise LlmNotConfigured("GEMINI_API_KEY is not set")
    return ChatGoogleGenerativeAI(
        model=model,
        google_api_key=settings.gemini_api_key,
        timeout=settings.llm_request_timeout_seconds,
        max_retries=settings.llm_max_retries,
        callbacks=[COST_CALLBACK],
        **_gemini_kwargs(model),
    )


def _openai_compatible(
    settings: Settings,
    *,
    model: str,
    api_key: SecretStr | None,
    base_url: str | None,
    name: str,
    extra_body: dict[str, Any] | None = None,
) -> BaseChatModel:
    if api_key is None:
        raise LlmNotConfigured(f"the {name} API key is not set")
    if base_url == OPENROUTER_URL:
        extra_body = {**(extra_body or {}), **OPENROUTER_USAGE}
    return ChatOpenAI(
        model=model,
        api_key=api_key,
        base_url=base_url,
        temperature=0.0,
        timeout=settings.llm_request_timeout_seconds,
        max_retries=settings.llm_max_retries,
        extra_body=extra_body,
        callbacks=[COST_CALLBACK],
    )


def openrouter_routing(settings: Settings) -> dict[str, Any] | None:
    """OpenRouter's provider preferences: only the listed providers, in that order,
    and only those that support every parameter sent (tools)."""
    if not settings.openrouter_providers:
        return None
    return {
        "provider": {
            "order": list(settings.openrouter_providers),
            "only": list(settings.openrouter_providers),
            "require_parameters": True,
        }
    }


def _provider_model(settings: Settings, provider: LlmProvider) -> BaseChatModel:
    match provider:
        case LlmProvider.GEMINI:
            return _gemini(settings, settings.gemini_model)
        case LlmProvider.OPENROUTER:
            if not settings.openrouter_model:
                raise LlmNotConfigured("OPENROUTER_MODEL is not set")
            return _openrouter(
                settings,
                settings.openrouter_model,
                routed=True,
                reasoning=settings.chat_reasoning,
            )
        case LlmProvider.DEEPSEEK:
            return _openai_compatible(
                settings,
                model=settings.deepseek_model,
                api_key=settings.deepseek_api_key,
                base_url=settings.deepseek_base_url,
                name="DeepSeek",
            )
        case LlmProvider.OPENAI:
            return _openai_compatible(
                settings,
                model=settings.openai_model,
                api_key=settings.openai_api_key,
                base_url=None,
                name="OpenAI",
            )


# CHAT_REASONING as OpenRouter's reasoning setting.
REASONING: dict[str, dict[str, Any]] = {
    "on": {"enabled": True},
    "low": {"effort": "low"},
    "off": {"enabled": False},
}


def _openrouter(
    settings: Settings, model: str, *, routed: bool = False, reasoning: str | None = None
) -> BaseChatModel:
    """``routed``: send OPENROUTER_PROVIDERS with the request (the main model only;
    other models may not be served by those providers). ``reasoning``: a
    CHAT_REASONING value; None or "default" leaves the model's default."""
    body = dict(openrouter_routing(settings) or {}) if routed else {}
    if reasoning in REASONING:
        body["reasoning"] = REASONING[reasoning]
    return _openai_compatible(
        settings,
        model=model,
        api_key=settings.openrouter_api_key,
        base_url=OPENROUTER_URL,
        name="OpenRouter",
        extra_body=body or None,
    )


def build_chat_models(settings: Settings) -> ChatModels:
    """Build from settings, or raise LlmNotConfigured.

    On OpenRouter everything goes through OpenRouter: OPENROUTER_FALLBACK_MODELS in
    order, and receipts read by OPENROUTER_VISION_MODEL (default: the main model).
    Otherwise the fallback is LLM_FALLBACK_MODEL on Gemini, when a Gemini key is set,
    and receipts are read by Gemini.
    """
    primary = _provider_model(settings, settings.llm_provider)
    if settings.llm_provider is LlmProvider.OPENROUTER:
        main = settings.openrouter_model
        routed = tuple(
            _openrouter(settings, m) for m in settings.openrouter_fallback_models if m != main
        )
        reader = settings.openrouter_vision_model
        eyes = _openrouter(settings, reader) if reader else primary
        return ChatModels(primary, routed, eyes, f"OpenRouter {main}")
    fallbacks: list[BaseChatModel] = []
    if settings.gemini_api_key is not None and settings.llm_fallback_model:
        is_same = (
            settings.llm_provider is LlmProvider.GEMINI
            and settings.llm_fallback_model == settings.gemini_model
        )
        if not is_same:
            fallbacks.append(_gemini(settings, settings.llm_fallback_model))
    vision: BaseChatModel | None = None
    if settings.llm_provider is LlmProvider.GEMINI:
        vision = primary
    elif settings.gemini_api_key is not None:
        vision = _gemini(settings, settings.gemini_model)
    return ChatModels(primary, tuple(fallbacks), vision, settings.llm_provider.value)


def _quick(settings: Settings, model: str) -> BaseChatModel:
    """An OpenRouter model with reasoning off, for short reads and extractions: DeepSeek
    thinks by default, which turns a 2-second read into a minute and can use up the
    reply's length. Routed like the main model when it is the main one."""
    routing = openrouter_routing(settings) if model == settings.openrouter_model else None
    return _openai_compatible(
        settings,
        model=model,
        api_key=settings.openrouter_api_key,
        base_url=OPENROUTER_URL,
        name="OpenRouter",
        extra_body={**(routing or {}), "reasoning": {"enabled": False}},
    )


def _quick_or(settings: Settings, override: str | None, primary: BaseChatModel) -> BaseChatModel:
    """``override`` on OpenRouter when set, else the main model; both without reasoning
    on OpenRouter. Other providers keep the main model as it is."""
    if override and settings.openrouter_api_key is not None:
        return _quick(settings, override)
    if settings.llm_provider is LlmProvider.OPENROUTER and settings.openrouter_model:
        return _quick(settings, settings.openrouter_model)
    return primary


def build_screener(settings: Settings, primary: BaseChatModel) -> BaseChatModel:
    """The cheap model that screens emails: EMAIL_CLASSIFIER_MODEL on OpenRouter when
    set, otherwise the main model, without reasoning."""
    return _quick_or(settings, settings.email_classifier_model, primary)


def build_email_reader(settings: Settings, primary: BaseChatModel) -> BaseChatModel:
    """The model that reads a payment or booking out of an email: the main model,
    without reasoning, so a read fits well inside its time limit."""
    return _quick_or(settings, None, primary)


def build_space_suggester(settings: Settings, primary: BaseChatModel) -> BaseChatModel:
    """The model that decides whether a chat message belongs in a space: SPACE_SUGGESTION_MODEL on
    OpenRouter, thinking a little (it scored best that way, and takes no request without), else
    the main model without reasoning."""
    if settings.space_suggestion_model and settings.openrouter_api_key is not None:
        return _openrouter(settings, settings.space_suggestion_model, reasoning="low")
    return _quick_or(settings, None, primary)


def build_memory_model(settings: Settings, primary: BaseChatModel) -> BaseChatModel:
    """The model that keeps long-term memory: MEMORY_MODEL on OpenRouter when set,
    otherwise the main model, without reasoning."""
    return _quick_or(settings, settings.memory_model, primary)


def build_screenshot_reader(settings: Settings, vision: BaseChatModel) -> BaseChatModel:
    """The model that reads travel screenshots: the photo model without reasoning on
    OpenRouter (6 to 9 seconds a screenshot instead of 13 to 20, as accurate)."""
    if settings.llm_provider is LlmProvider.OPENROUTER and settings.openrouter_api_key:
        name = settings.openrouter_vision_model or settings.openrouter_model
        if name:
            return _quick(settings, name)
    return vision


def build_image_look_models(
    settings: Settings, vision: BaseChatModel
) -> tuple[BaseChatModel, BaseChatModel | None]:
    """The first look at an image: IMAGE_LOOK_MODEL (else the main model) without
    reasoning, with the photo model as its fallback, on OpenRouter. Elsewhere the
    photo model looks alone."""
    if settings.llm_provider is not LlmProvider.OPENROUTER or not settings.openrouter_api_key:
        return vision, None
    fast = settings.image_look_model or settings.openrouter_model
    slow = settings.openrouter_vision_model or settings.openrouter_model
    if not fast:
        return vision, None
    fallback = _quick(settings, slow) if slow and slow != fast else None
    return _quick(settings, fast), fallback


# The research team's writer when RESEARCH_MODEL isn't set. Chosen on 5 October 2026
# from 11 models, each writing the same plans for three made-up stocks, graded blind:
# the most faithful to the figures, about 8 seconds and $0.002 a plan.
DEFAULT_RESEARCH_MODEL = "openai/gpt-6-luna-pro"


def build_research_models(
    settings: Settings, primary: BaseChatModel
) -> tuple[BaseChatModel, BaseChatModel]:
    """The research team's analysts and lead: RESEARCH_MODEL (else GPT-6 Luna Pro) and
    RESEARCH_LEAD_MODEL on OpenRouter; the main model without OpenRouter. All without
    reasoning: with it, DeepSeek took 50 to 95 seconds a write-up and ran past the step
    limit; without it, 2 to 8 seconds, as good to read."""
    if settings.openrouter_api_key is None:
        return primary, primary
    analyst = _quick(settings, settings.research_model or DEFAULT_RESEARCH_MODEL)
    lead = analyst
    if settings.research_lead_model:
        lead = _quick(settings, settings.research_lead_model)
    return analyst, lead


def build_research_reviewer(settings: Settings) -> BaseChatModel | None:
    """RESEARCH_REVIEW_MODEL, a stronger model that checks and tidies the finished
    write-up, on OpenRouter; unset (the default), plans aren't reviewed."""
    if not settings.research_review_model or settings.openrouter_api_key is None:
        return None
    return _openai_compatible(
        settings,
        model=settings.research_review_model,
        api_key=settings.openrouter_api_key,
        base_url=OPENROUTER_URL,
        name="OpenRouter",
        extra_body={"reasoning": {"effort": "low"}},
    )


def build_travel_sorter(settings: Settings, model: str) -> BaseChatModel:
    """The model that sorts web answers into lines for trip research: no reasoning,
    so each call takes seconds."""
    return _quick(settings, model)


def build_web_writer(settings: Settings, model: str) -> BaseChatModel:
    """The model that answers a chat lookup from web pages: no reasoning, no tools."""
    return _quick(settings, model)


def text_of(content: Any) -> str:
    """Plain text from a model reply; Gemini may return a list of typed parts."""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            item if isinstance(item, str) else str(item.get("text", ""))
            for item in content
            if isinstance(item, str) or (isinstance(item, dict) and item.get("type") == "text")
        ]
        return "\n".join(p for p in parts if p).strip()
    return str(content).strip()


def model_id(model: BaseChatModel) -> str | None:
    """The id a chat model was built with, as the provider names it; None when it has none."""
    found = getattr(model, "model_name", None) or getattr(model, "model", None)
    return str(found) if found else None
