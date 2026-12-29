"""Application settings, validated at startup.

Settings fail closed: a required value that is missing or malformed stops the
process instead of falling back to a default.
"""

import json
from decimal import Decimal
from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Literal, Self

from pydantic import Field, PostgresDsn, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Environment(StrEnum):
    DEV = "dev"
    TEST = "test"
    PROD = "prod"


class LlmProvider(StrEnum):
    GEMINI = "gemini"
    OPENROUTER = "openrouter"
    DEEPSEEK = "deepseek"
    OPENAI = "openai"


DEFAULT_STT_MODEL = "openai/gpt-4o-mini-transcribe"
DEFAULT_STT_FALLBACK_MODEL = "openai/whisper-large-v3-turbo"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", frozen=True)

    environment: Environment = Environment.DEV
    # No default: the app must never start against an implicit database.
    database_url: PostgresDsn = Field(...)
    # The role every connection switches to (SET ROLE), so row-level security applies to the
    # app though the login is the owner. Empty: stay the login user (an old database from
    # before migration 0056).
    db_app_role: str = Field(default="nexus_app", pattern=r"^([A-Za-z_][A-Za-z0-9_]*)?$")

    # --- Telegram. Unset token = Telegram channel disabled. ---
    telegram_bot_token: SecretStr | None = None
    telegram_webhook_secret: SecretStr | None = None
    # The owner's Telegram user id (same as their private chat id).
    admin_telegram_chat_id: int | None = None
    # Further Telegram user ids allowed to use the bot, comma separated.
    telegram_allowed_user_ids: Annotated[tuple[int, ...], NoDecode] = ()
    default_home_currency: str = "SGD"
    default_timezone: str = "Asia/Singapore"

    # --- Web. The origin browsers use; CSRF checks compare against it. ---
    web_origin: str | None = None
    railway_public_domain: str | None = None

    # --- Public live demo: POST /api/demo gives a visitor a private, seeded account for 24
    # hours. Off unless DEMO_ENABLED=true. TRUSTED_PROXY_HOPS is how many proxies in front of
    # the app add to X-Forwarded-For (Railway: 1; 0 ignores the header): the client address is
    # the entry that many from the right, and the per-address limit on new demos uses it. ---
    demo_enabled: bool = False
    trusted_proxy_hops: int = Field(1, ge=0, le=5)

    # --- Views (ADR 0005): Prime brings a view of the user's data into the chat (the
    # ``present`` tool and the safety net), streamed as ``view.show`` and kept with the
    # reply. Off unless VIEWS_ENABLED=true: no tool, no prompt rule, no frames, nothing stored. ---
    views_enabled: bool = False

    # --- Stage demo (unreleased/stage): the voice-first co-planning page and its socket,
    # ``/api/unreleased/stage``. Off unless STAGE_DEMO_ENABLED=true: no routes answer, no
    # store or broadcaster starts. ---
    stage_demo_enabled: bool = False

    # --- Spaces (ADR 0009): pages the user asks Prime for, drawn from a library of tested
    # blocks, ``/api/spaces``. The kill switch: off unless SPACES_ENABLED=true, and then only
    # for users who have the ``spaces`` feature on (``user_features``). Off: every route
    # answers 404 and ``me.spaces_enabled`` is false. ---
    spaces_enabled: bool = False

    # --- Health -> Gym: where exercise images are served from. The default is the
    # free-exercise-db repository at the commit the catalogue was built from (its README
    # allows this); point it at your own host or bucket once the images are copied there. ---
    exercise_image_base_url: str = (
        "https://raw.githubusercontent.com/yuhonas/free-exercise-db/"
        "f00c92c7dcf1216a928a52c3706c7ce8e2f71ed5/exercises/"
    )

    # --- Background jobs (reminders, budget alerts). Unset: on in prod only, so
    # tests and local runs don't send messages unless asked to. ---
    jobs_enabled: bool | None = None

    # --- Receipt archive: a private S3-compatible bucket (Railway bucket variables).
    # All or nothing; unset = receipts aren't kept. ---
    storage_bucket: str | None = None
    storage_endpoint: str | None = None
    storage_region: str = "auto"
    storage_access_key_id: SecretStr | None = None
    storage_secret_access_key: SecretStr | None = None
    storage_path_style: bool = False

    # --- Connect Gmail (Google OAuth client). Unset = not offered. Requires
    # TOKEN_ENCRYPTION_KEY: refresh tokens are never stored in the clear. ---
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    # One or more Fernet keys, comma separated; the first encrypts.
    token_encryption_key: SecretStr | None = None
    # A cheap OpenRouter model that screens emails before the main model reads
    # them (needs OPENROUTER_API_KEY). Unset = the main model screens too.
    email_classifier_model: str | None = None
    # A cheap OpenRouter model that keeps Nexus's long-term memory after each turn
    # (needs OPENROUTER_API_KEY). Unset = the main model.
    memory_model: str | None = None
    # The OpenRouter model that decides whether a chat message belongs in one of the user's spaces
    # (needs OPENROUTER_API_KEY; docs/EVALS.md, "Space suggestions"). Blank = the main model.
    space_suggestion_model: str | None = "mistralai/mistral-5-flash"
    # --- Forwarding addresses on AgentMail, for other mail providers. Unset = not
    # offered. Also requires TOKEN_ENCRYPTION_KEY. ---
    agentmail_api_key: SecretStr | None = None
    # A custom domain set up in AgentMail; unset = AgentMail's own (agentmail.to).
    agentmail_domain: str | None = None

    # --- Daily stock prices (Tiingo end-of-day). Unset = holdings aren't valued. ---
    tiingo_api_key: SecretStr | None = None
    # --- Company news, earnings dates and live quotes (Finnhub). Unset = none are fetched,
    # and prices stay at the last close. ---
    finnhub_api_key: SecretStr | None = None

    # --- The Investment research team (OpenRouter model ids). Unset: the analysts use
    # GPT-6 Luna Pro, and the lead analyst uses RESEARCH_MODEL. ---
    research_model: str | None = None
    research_lead_model: str | None = None
    # A stronger model that reviews each finished plan's write-up (e.g.
    # openai/gpt-6.1-sol). Unset: no review.
    research_review_model: str | None = None
    # --- Trip research (Travel). Pages are sorted by TRAVEL_RESEARCH_MODEL or the main
    # model through OpenRouter (its key), which also searches when Tavily can't.
    # SERPAPI_API_KEY adds live flight and hotel prices from Google Flights and Hotels;
    # unset, costs come from web search. ---
    travel_research_model: str | None = None
    serpapi_api_key: SecretStr | None = None
    # Also the chat's live fares, product prices and flight status. SERPAPI_MONTHLY_SEARCHES
    # is a hard stop on the searches made in a calendar month (UTC), trip research and chat
    # together: the free plan's 250, less a few spare. 0 makes none.
    serpapi_monthly_searches: int = Field(240, ge=0)
    # --- Web search with each page's text (Tavily). Unset: research reads only the
    # answer and links from OpenRouter's web search. TAVILY_MONTHLY_CREDITS is the
    # plan's monthly allowance (the free plan's 1,000), shared out between travel,
    # investment and general search; past a product's share, it uses OpenRouter. ---
    tavily_api_key: SecretStr | None = None
    tavily_monthly_credits: int = Field(1000, ge=0)
    # --- Google Maps places on trips (Places API (New)): ratings, regular hours and
    # reviews for plans, places to visit and hotels. Unset = no place lookups. ---
    google_places_api_key: SecretStr | None = None
    # A second key for the map drawn in the browser (Maps JavaScript API only, limited
    # to this site's address in Google Cloud). It's sent to the page, so never the
    # server key above. Unset = no map; travel times still show.
    google_maps_browser_key: str | None = None

    # --- LLM. Names match the pre-rebuild deployment's variables. ---
    llm_provider: LlmProvider = LlmProvider.GEMINI
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.7-flash"
    llm_fallback_model: str | None = None
    # Who receives health data when a user allows it, as the consent screen tells them. Unset:
    # the name and country of the LLM_PROVIDER in use (``domain.health.PROVIDER_DEFAULTS``).
    # Set them when the traffic really goes elsewhere, e.g. OpenRouter routed to one provider.
    ai_provider_name: str | None = None
    ai_provider_country: str | None = None
    openrouter_api_key: SecretStr | None = None
    openrouter_model: str | None = None
    # With LLM_PROVIDER=openrouter everything goes through OpenRouter, and Gemini is
    # never used: fallbacks, tried in order (comma separated), and the model that
    # reads receipt photos (unset = OPENROUTER_MODEL, which must then take images).
    openrouter_fallback_models: Annotated[tuple[str, ...], NoDecode] = ()
    openrouter_vision_model: str | None = None
    # The fast first look at every image (what it is, and its text), before it's
    # routed. Unset = OPENROUTER_MODEL (which must take images); the photo model above
    # takes over when it's slow or fails.
    image_look_model: str | None = None
    # Which OpenRouter providers may serve OPENROUTER_MODEL, in order of preference
    # (comma separated slugs, e.g. "deepinfra,fireworks"). Unset: OpenRouter picks,
    # cheapest first, which can land on hosts that handle tool calls poorly.
    openrouter_providers: Annotated[tuple[str, ...], NoDecode] = ()
    # How much OPENROUTER_MODEL reasons before it answers in chat: low (the default;
    # as accurate as on in the evaluation set and faster), on, off, or default (send
    # nothing: the model's own default, which for DeepSeek is on).
    chat_reasoning: Literal["low", "on", "off", "default"] = "low"
    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-v4-flash"
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4o-mini"
    # --- Voice notes (speech to text through OpenRouter, so OPENROUTER_API_KEY turns them
    # on). The fallback answers when STT_MODEL fails; blank = no fallback. ---
    stt_model: str = Field(default=DEFAULT_STT_MODEL, min_length=1)
    stt_fallback_model: str | None = DEFAULT_STT_FALLBACK_MODEL
    # --- Stage demo text to speech (OpenRouter audio/speech, uses OPENROUTER_API_KEY). ---
    stage_tts_model: str = "google/gemini-3.8-flash-lite-tts"
    stage_tts_voice: str = "Kore"
    stage_tts_url: str = "https://openrouter.ai/api/v1/audio/speech"
    # Daily per-user spend caps (USD, UTC day) for Stage speech; 0 disables that direction.
    stage_stt_daily_cap_usd: Decimal = Field(default=Decimal("1.00"), ge=Decimal(0))
    stage_tts_daily_cap_usd: Decimal = Field(default=Decimal("1.00"), ge=Decimal(0))
    llm_request_timeout_seconds: float = Field(default=30.0, gt=0)
    llm_max_retries: int = Field(default=2, ge=0)

    @field_validator("database_url", mode="before")
    @classmethod
    def _use_asyncpg_driver(cls, value: object) -> object:
        """Accept the plain URLs Railway and docker-compose hand out."""
        if isinstance(value, str):
            for prefix in ("postgres://", "postgresql://"):
                if value.startswith(prefix):
                    return "postgresql+asyncpg://" + value.removeprefix(prefix)
        return value

    @field_validator("database_url")
    @classmethod
    def _require_asyncpg(cls, value: PostgresDsn) -> PostgresDsn:
        if value.scheme != "postgresql+asyncpg":
            raise ValueError("database_url must use the postgresql+asyncpg driver")
        return value

    @field_validator("llm_provider", mode="before")
    @classmethod
    def _lowercase_provider(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("openrouter_fallback_models", "openrouter_providers", mode="before")
    @classmethod
    def _split_models(cls, value: object) -> object:
        """Comma separated ("a/b, c/d") or a JSON list (["a/b", "c/d"])."""
        if isinstance(value, str):
            text = value.strip()
            if text.startswith("["):
                parsed = json.loads(text)
                return tuple(str(v).strip() for v in parsed if str(v).strip())
            return tuple(part.strip() for part in text.split(",") if part.strip())
        return value

    @field_validator("telegram_allowed_user_ids", mode="before")
    @classmethod
    def _split_ids(cls, value: object) -> object:
        if isinstance(value, str):
            return tuple(int(part) for part in value.replace(" ", "").split(",") if part)
        return value

    # --- Operations. OPS_TOKEN lets a script read GET /api/ops/report (as
    # "Authorization: Bearer <token>"); unset, only the owner can, signed in.
    # OPS_SALT keys the hash that stands for a user in ops events; unset, the
    # webhook secret does. OPS_EVENTS=false records none.
    ops_token: SecretStr | None = None
    ops_salt: SecretStr | None = None
    ops_events: bool = True
    # Tickets: with both set, every 6 hours each problem in the last OPS_TICKET_HOURS
    # at OPS_TICKET_SEVERITY or worse keeps one GitHub issue (labelled "ops") in
    # OPS_GITHUB_REPO ("owner/name") up to date. The token needs only Issues read and
    # write on that repository.
    ops_github_token: SecretStr | None = None
    ops_github_repo: str | None = None
    ops_ticket_hours: int = Field(72, ge=1, le=24 * 30)
    ops_ticket_severity: Literal["high", "medium", "low"] = "medium"

    @property
    def ops_tickets_enabled(self) -> bool:
        return self.ops_github_token is not None and bool(self.ops_github_repo)

    @field_validator(
        "telegram_bot_token",
        "telegram_webhook_secret",
        "ops_token",
        "ops_salt",
        "ops_github_token",
        "ops_github_repo",
        "gemini_api_key",
        "openrouter_api_key",
        "stt_fallback_model",
        "deepseek_api_key",
        "openai_api_key",
        "google_client_id",
        "google_client_secret",
        "token_encryption_key",
        "email_classifier_model",
        "memory_model",
        "space_suggestion_model",
        "research_model",
        "research_lead_model",
        "research_review_model",
        "travel_research_model",
        "serpapi_api_key",
        "tavily_api_key",
        "google_places_api_key",
        "google_maps_browser_key",
        "image_look_model",
        "agentmail_api_key",
        "agentmail_domain",
        "tiingo_api_key",
        "finnhub_api_key",
        "storage_access_key_id",
        "storage_secret_access_key",
        "storage_bucket",
        "storage_endpoint",
        mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        return None if isinstance(value, str) and not value.strip() else value

    @model_validator(mode="after")
    def _telegram_needs_its_guards(self) -> Self:
        if self.telegram_bot_token is not None:
            if self.telegram_webhook_secret is None:
                raise ValueError("TELEGRAM_WEBHOOK_SECRET is required when Telegram is enabled")
            if self.admin_telegram_chat_id is None:
                raise ValueError("ADMIN_TELEGRAM_CHAT_ID is required when Telegram is enabled")
        return self

    @model_validator(mode="after")
    def _storage_all_or_nothing(self) -> Self:
        parts = {
            "STORAGE_BUCKET": self.storage_bucket,
            "STORAGE_ENDPOINT": self.storage_endpoint,
            "STORAGE_ACCESS_KEY_ID": self.storage_access_key_id,
            "STORAGE_SECRET_ACCESS_KEY": self.storage_secret_access_key,
        }
        missing = [name for name, value in parts.items() if value is None]
        if missing and len(missing) < len(parts):
            raise ValueError(f"receipt storage is half configured; missing {', '.join(missing)}")
        return self

    @model_validator(mode="after")
    def _gmail_needs_encryption(self) -> Self:
        if (self.google_client_id is None) != (self.google_client_secret is None):
            raise ValueError("GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET go together")
        if self.google_client_id is not None and self.token_encryption_key is None:
            raise ValueError("TOKEN_ENCRYPTION_KEY is required to connect Gmail")
        if self.agentmail_api_key is not None and self.token_encryption_key is None:
            raise ValueError("TOKEN_ENCRYPTION_KEY is required for forwarding addresses")
        if self.token_encryption_key is not None:
            from nexus.infra.crypto.fernet import FernetCipher

            FernetCipher(self.token_encryption_key.get_secret_value())  # fails on a bad key
        return self

    @property
    def speech_enabled(self) -> bool:
        """Voice notes need OpenRouter's key; without it they are politely declined."""
        return self.openrouter_api_key is not None

    @property
    def gmail_enabled(self) -> bool:
        return self.google_client_id is not None and self.web_enabled

    @property
    def forwarding_enabled(self) -> bool:
        return self.agentmail_api_key is not None and self.web_enabled

    @property
    def storage_enabled(self) -> bool:
        return self.storage_bucket is not None

    @property
    def database_url_str(self) -> str:
        return str(self.database_url)

    @property
    def public_origin(self) -> str | None:
        if self.web_origin:
            return self.web_origin.rstrip("/")
        if self.railway_public_domain:
            return f"https://{self.railway_public_domain.strip()}"
        return None

    @property
    def web_enabled(self) -> bool:
        """The web app needs Telegram (login) and a known origin (CSRF)."""
        return self.telegram_enabled and self.public_origin is not None

    @property
    def run_jobs(self) -> bool:
        if self.jobs_enabled is not None:
            return self.jobs_enabled
        return self.environment is Environment.PROD

    @property
    def telegram_enabled(self) -> bool:
        return self.telegram_bot_token is not None

    @property
    def allowed_telegram_user_ids(self) -> frozenset[int]:
        owner = {self.admin_telegram_chat_id} if self.admin_telegram_chat_id is not None else set()
        return frozenset(owner | set(self.telegram_allowed_user_ids))


@lru_cache
def get_settings() -> Settings:
    return Settings()
