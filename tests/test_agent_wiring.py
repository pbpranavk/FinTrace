"""Verify package structure and `agent.py` wiring."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import ModuleType
from unittest.mock import MagicMock

import pytest
from earnings_research_agent.config import Settings

REPO_ROOT = Path(__file__).resolve().parent.parent
PKG_DIR = REPO_ROOT / "earnings_research_agent"


def test_required_scaffold_paths_exist() -> None:
    required = [
        PKG_DIR / "__init__.py",
        PKG_DIR / "agent.py",
        PKG_DIR / "config.py",
        PKG_DIR / "secrets.py",
        PKG_DIR / "model_armor.py",
        PKG_DIR / "sub_agents" / "__init__.py",
        PKG_DIR / "tools" / "__init__.py",
        PKG_DIR / "evals" / "test_config.json",
        PKG_DIR / "evals" / "smoke.evalset.json",
        REPO_ROOT / "Dockerfile",
        REPO_ROOT / "compose.yaml",
        REPO_ROOT / ".github" / "workflows" / "ci.yml",
        REPO_ROOT / "pyproject.toml",
        REPO_ROOT / ".env.example",
    ]
    missing = [str(p.relative_to(REPO_ROOT)) for p in required if not p.exists()]
    assert not missing, f"Missing required files: {missing}"


def test_create_app_wires_vertex_secrets_and_model_armor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    google_mod = sys.modules.setdefault("google", ModuleType("google"))
    adk_mod = ModuleType("google.adk")
    agents_mod = ModuleType("google.adk.agents")
    apps_mod = ModuleType("google.adk.apps")

    class FakeLlmAgent:
        def __init__(self, **kwargs: object) -> None:
            self.kwargs = kwargs

    class FakeApp:
        def __init__(self, *, name: str, root_agent: FakeLlmAgent, plugins: list[object]) -> None:
            self.plugins = plugins
            self.name = name
            self.root_agent = root_agent

    agents_mod.LlmAgent = FakeLlmAgent
    apps_mod.App = FakeApp

    monkeypatch.setattr(google_mod, "adk", adk_mod, raising=False)
    monkeypatch.setitem(sys.modules, "google.adk", adk_mod)
    monkeypatch.setitem(sys.modules, "google.adk.agents", agents_mod)
    monkeypatch.setitem(sys.modules, "google.adk.apps", apps_mod)
    monkeypatch.delitem(sys.modules, "earnings_research_agent.agent", raising=False)

    monkeypatch.setattr("earnings_research_agent.sub_agents.build_sub_agents", lambda *a, **k: [])

    agent_module = importlib.import_module("earnings_research_agent.agent")

    fake_secrets = MagicMock()
    settings = Settings(
        app_name="earnings_research_agent",
        gcp_project="fintrace-ci",
        use_vertex_ai=True,
        use_secret_manager=True,
        secret_manager_preload_ids=("data-api-key",),
        model_armor_enabled=True,
        model_armor_prompt_template="projects/fintrace-ci/locations/us-central1/templates/prompt",
        model_armor_response_template=(
            "projects/fintrace-ci/locations/us-central1/templates/response"
        ),
    )

    app = agent_module.create_app(settings=settings, secret_manager=fake_secrets)
    assert app.name == "earnings_research_agent"
    assert app.root_agent.kwargs["before_model_callback"] is not None
    assert app.root_agent.kwargs["after_model_callback"] is not None
    fake_secrets.preload.assert_called_once_with(("data-api-key",))
