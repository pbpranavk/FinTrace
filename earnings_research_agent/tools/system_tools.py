"""Baseline diagnostic tools for verifying ADK runtime and GCP wiring."""

from __future__ import annotations

from typing import Any

from earnings_research_agent.config import get_settings


def get_runtime_status() -> dict[str, Any]:
    """Return non-sensitive runtime status for the FinTrace agent environment.

    Useful as a smoke-test tool in `adk web`, `adk run`, and `adk eval` to confirm
    Vertex AI, Secret Manager, and Model Armor configuration flags.
    """
    settings = get_settings()
    return {
        "app_name": settings.app_name,
        "app_env": settings.app_env,
        "model": settings.adk_model,
        "use_vertex_ai": settings.use_vertex_ai,
        "gcp_project_configured": bool(settings.gcp_project),
        "gcp_location": settings.gcp_location,
        "secret_manager_enabled": settings.use_secret_manager,
        "model_armor_enabled": settings.model_armor_enabled,
    }
