"""Configuration management for the FinTrace Earnings Research Agent."""

from __future__ import annotations

import os
from collections.abc import Mapping
from functools import lru_cache

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field


def _parse_bool(raw: str | None, *, default: bool = False) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_csv(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _clean_optional(raw: str | None) -> str | None:
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped or None


class Settings(BaseModel):
    """Runtime settings loaded from environment variables and optional `.env` file."""

    model_config = ConfigDict(frozen=True, protected_namespaces=())

    app_name: str = "earnings_research_agent"
    app_env: str = "local"
    log_level: str = "INFO"
    adk_model: str = "gemini-3.5-flash"

    run_token_budget: int = Field(default=100_000, ge=1)
    max_output_tokens: int = Field(default=4096, ge=1)
    max_model_calls: int = Field(default=8, ge=1)
    cloud_trace_enabled: bool = False

    # Vertex AI & GCP credentials
    use_vertex_ai: bool = True
    gcp_project: str | None = None
    gcp_location: str = "us-central1"
    google_application_credentials: str | None = None

    # Secret Manager
    use_secret_manager: bool = False
    secret_manager_preload_ids: tuple[str, ...] = Field(default_factory=tuple)

    # Model Armor
    model_armor_enabled: bool = False
    model_armor_location: str = "us-central1"
    model_armor_prompt_template: str | None = None
    model_armor_response_template: str | None = None
    model_armor_fail_closed: bool = True

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        """Build `Settings` from the given mapping (defaults to `os.environ`)."""
        source = os.environ if env is None else env
        cloud_location = _clean_optional(source.get("GOOGLE_CLOUD_LOCATION")) or "us-central1"
        gcp_location = _clean_optional(source.get("VERTEX_AI_LOCATION")) or cloud_location
        return cls(
            run_token_budget=int(source.get("RUN_TOKEN_BUDGET", "100000")),
            max_output_tokens=int(source.get("MAX_OUTPUT_TOKENS", "4096")),
            max_model_calls=int(source.get("MAX_MODEL_CALLS", "8")),
            cloud_trace_enabled=_parse_bool(source.get("CLOUD_TRACE_ENABLED")),
            app_name=_clean_optional(source.get("APP_NAME")) or "earnings_research_agent",
            app_env=_clean_optional(source.get("APP_ENV")) or "local",
            log_level=(_clean_optional(source.get("LOG_LEVEL")) or "INFO").upper(),
            adk_model=_clean_optional(source.get("ADK_MODEL")) or "gemini-3.5-flash",
            use_vertex_ai=_parse_bool(source.get("GOOGLE_GENAI_USE_VERTEXAI"), default=True),
            gcp_project=_clean_optional(source.get("GOOGLE_CLOUD_PROJECT")),
            gcp_location=gcp_location,
            google_application_credentials=_clean_optional(
                source.get("GOOGLE_APPLICATION_CREDENTIALS")
            ),
            use_secret_manager=_parse_bool(source.get("USE_SECRET_MANAGER"), default=False),
            secret_manager_preload_ids=_parse_csv(source.get("SECRET_MANAGER_PRELOAD_IDS")),
            model_armor_enabled=_parse_bool(source.get("MODEL_ARMOR_ENABLED"), default=False),
            model_armor_location=_clean_optional(source.get("MODEL_ARMOR_LOCATION"))
            or cloud_location,
            model_armor_prompt_template=_clean_optional(source.get("MODEL_ARMOR_PROMPT_TEMPLATE")),
            model_armor_response_template=_clean_optional(
                source.get("MODEL_ARMOR_RESPONSE_TEMPLATE")
            ),
            model_armor_fail_closed=_parse_bool(
                source.get("MODEL_ARMOR_FAIL_CLOSED"), default=True
            ),
        )

    def validate_vertex_ai_config(self) -> None:
        """Raise ValueError if Vertex AI is enabled without a GCP project ID."""
        if self.use_vertex_ai and not self.gcp_project:
            raise ValueError(
                "GOOGLE_CLOUD_PROJECT must be set when GOOGLE_GENAI_USE_VERTEXAI is enabled."
            )

    def validate_model_armor_config(self) -> None:
        """Raise ValueError if Model Armor is enabled without any template configured."""
        if self.model_armor_enabled and not (
            self.model_armor_prompt_template or self.model_armor_response_template
        ):
            raise ValueError(
                "At least one of MODEL_ARMOR_PROMPT_TEMPLATE or MODEL_ARMOR_RESPONSE_TEMPLATE "
                "must be set when MODEL_ARMOR_ENABLED is true."
            )

    def configure_vertex_ai_env(self) -> dict[str, str]:
        """Export Vertex AI environment variables expected by `google-adk` / `google-genai`."""
        applied: dict[str, str] = {
            "GOOGLE_GENAI_USE_VERTEXAI": "TRUE" if self.use_vertex_ai else "FALSE",
            "GOOGLE_CLOUD_LOCATION": self.gcp_location,
        }
        if self.gcp_project:
            applied["GOOGLE_CLOUD_PROJECT"] = self.gcp_project
        if self.google_application_credentials:
            applied["GOOGLE_APPLICATION_CREDENTIALS"] = self.google_application_credentials

        for key, value in applied.items():
            os.environ[key] = value
        return applied


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load `.env` (without overriding existing env vars) and return cached `Settings`."""
    load_dotenv(override=False)
    return Settings.from_env()
