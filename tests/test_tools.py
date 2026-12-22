"""Unit tests for baseline agent tools."""

from __future__ import annotations

import pytest

from earnings_research_agent.config import get_settings
from earnings_research_agent.tools import build_tools, get_runtime_status


def test_build_tools_exposes_runtime_status() -> None:
    tools = build_tools()
    assert get_runtime_status in tools


def test_get_runtime_status_returns_safe_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "fintrace-test")
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "TRUE")
    monkeypatch.setenv("USE_SECRET_MANAGER", "true")
    monkeypatch.setenv("MODEL_ARMOR_ENABLED", "false")

    try:
        status = get_runtime_status()
    finally:
        get_settings.cache_clear()

    assert status["app_name"] == "earnings_research_agent"
    assert status["use_vertex_ai"] is True
    assert status["gcp_project_configured"] is True
    assert status["secret_manager_enabled"] is True
    assert status["model_armor_enabled"] is False
    assert "fintrace-test" not in str(status)
