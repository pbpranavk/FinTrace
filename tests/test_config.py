"""Unit tests for configuration loading and Vertex AI environment setup."""

from __future__ import annotations

import pytest
from earnings_research_agent.config import Settings


def test_settings_defaults() -> None:
    settings = Settings.from_env({})
    assert settings.app_name == "earnings_research_agent"
    assert settings.use_vertex_ai is True
    assert settings.gcp_project is None
    assert settings.gcp_location == "us-central1"
    assert settings.use_secret_manager is False
    assert settings.model_armor_enabled is False
    assert settings.model_armor_location == "us-central1"
    assert settings.model_armor_fail_closed is True


def test_settings_parses_env_values() -> None:
    env = {
        "APP_NAME": "earnings_research_agent",
        "APP_ENV": "staging",
        "LOG_LEVEL": "debug",
        "ADK_MODEL": "gemini-2.5-pro",
        "GOOGLE_GENAI_USE_VERTEXAI": "true",
        "GOOGLE_CLOUD_PROJECT": "fintrace-staging",
        "GOOGLE_CLOUD_LOCATION": "us-east4",
        "GOOGLE_APPLICATION_CREDENTIALS": "/tmp/adc.json",  # noqa: S108 - fixture value only
        "USE_SECRET_MANAGER": "1",
        "SECRET_MANAGER_PRELOAD_IDS": "alpha-key, beta-key ,",
        "MODEL_ARMOR_ENABLED": "yes",
        "MODEL_ARMOR_LOCATION": "us-central1",
        "MODEL_ARMOR_PROMPT_TEMPLATE": (
            "projects/fintrace-staging/locations/us-central1/templates/prompt-guard"
        ),
        "MODEL_ARMOR_RESPONSE_TEMPLATE": (
            "projects/fintrace-staging/locations/us-central1/templates/response-guard"
        ),
        "MODEL_ARMOR_FAIL_CLOSED": "false",
    }
    settings = Settings.from_env(env)
    assert settings.app_env == "staging"
    assert settings.log_level == "DEBUG"
    assert settings.adk_model == "gemini-2.5-pro"
    assert settings.gcp_project == "fintrace-staging"
    assert settings.gcp_location == "us-east4"
    assert settings.use_secret_manager is True
    assert settings.secret_manager_preload_ids == ("alpha-key", "beta-key")
    assert settings.model_armor_enabled is True
    assert settings.model_armor_location == "us-central1"
    assert settings.model_armor_fail_closed is False


def test_validate_vertex_ai_requires_project() -> None:
    settings = Settings(use_vertex_ai=True, gcp_project=None)
    with pytest.raises(ValueError, match="GOOGLE_CLOUD_PROJECT"):
        settings.validate_vertex_ai_config()


def test_validate_model_armor_requires_template_when_enabled() -> None:
    settings = Settings(model_armor_enabled=True)
    with pytest.raises(ValueError, match="MODEL_ARMOR_PROMPT_TEMPLATE"):
        settings.validate_model_armor_config()


def test_configure_vertex_ai_env_exports_expected_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GOOGLE_GENAI_USE_VERTEXAI", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_LOCATION", raising=False)
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)

    settings = Settings(
        use_vertex_ai=True,
        gcp_project="fintrace-dev",
        gcp_location="us-central1",
        google_application_credentials="/tmp/sa.json",  # noqa: S108 - fixture value only
    )
    applied = settings.configure_vertex_ai_env()
    assert applied == {
        "GOOGLE_GENAI_USE_VERTEXAI": "TRUE",
        "GOOGLE_CLOUD_PROJECT": "fintrace-dev",
        "GOOGLE_CLOUD_LOCATION": "us-central1",
        "GOOGLE_APPLICATION_CREDENTIALS": "/tmp/sa.json",  # noqa: S108 - fixture value only
    }


def test_vertex_location_does_not_change_armor_region() -> None:
    settings = Settings.from_env(
        {"GOOGLE_CLOUD_LOCATION": "us-central1", "VERTEX_AI_LOCATION": "global"}
    )
    assert settings.gcp_location == "global"
    assert settings.model_armor_location == "us-central1"
