"""Root agent and ADK App wiring for FinTrace Earnings Research Agent."""

from __future__ import annotations

import logging

from google.adk.agents import LlmAgent
from google.adk.apps import App

from earnings_research_agent.config import Settings, get_settings
from earnings_research_agent.model_armor import ModelArmorService, build_model_armor_service
from earnings_research_agent.observability import RunBudgetPlugin, configure_tracing
from earnings_research_agent.secrets import SecretManagerService, build_secret_manager
from earnings_research_agent.sub_agents import build_sub_agents
from earnings_research_agent.tools import build_tools

logger = logging.getLogger(__name__)

ROOT_INSTRUCTION = """You are the FinTrace Earnings Research Agent coordinator.

Your role is to assist developers and financial analysts with earnings research workflows:
- Transfer every financial research request to research_workflow. Its validated memo is the
  final answer; preserve refusals and never fill missing facts yourself.
- Use available tools to gather verified data instead of guessing.
- For environment or configuration status questions, call `get_runtime_status` and summarize
  the result clearly.
- Never fabricate financial figures, citations, or secret values.
"""


def create_root_agent(
    settings: Settings | None = None,
    *,
    model_armor_service: ModelArmorService | None = None,
) -> LlmAgent:
    """Build the configured root `LlmAgent` with Model Armor callbacks wired."""
    resolved = settings or get_settings()
    armor = model_armor_service or build_model_armor_service(resolved)

    before_cb = armor.build_before_model_callback() if armor.enabled else None
    after_cb = armor.build_after_model_callback() if armor.enabled else None

    return LlmAgent(
        name=resolved.app_name,
        model=resolved.adk_model,
        description="Coordinates FinTrace earnings research workflows across sub-agents and tools.",
        instruction=ROOT_INSTRUCTION,
        sub_agents=build_sub_agents(
            resolved.adk_model,
            before_model_callback=before_cb,
            after_model_callback=after_cb,
        ),
        tools=[*build_tools()],
        before_model_callback=before_cb,
        after_model_callback=after_cb,
    )


def create_app(
    settings: Settings | None = None,
    *,
    secret_manager: SecretManagerService | None = None,
    model_armor_service: ModelArmorService | None = None,
) -> App:
    """Configure Vertex AI env, preload configured secrets, and return the ADK `App`."""
    resolved = settings or get_settings()
    logging.basicConfig(level=resolved.log_level)
    resolved.configure_vertex_ai_env()
    configure_tracing(resolved)

    secrets = secret_manager or build_secret_manager(resolved)
    if resolved.secret_manager_preload_ids:
        logger.info("Preloading %d configured secrets.", len(resolved.secret_manager_preload_ids))
        secrets.preload(resolved.secret_manager_preload_ids)

    agent = create_root_agent(resolved, model_armor_service=model_armor_service)
    return App(name=resolved.app_name, root_agent=agent, plugins=[RunBudgetPlugin(resolved)])


app = create_app()
root_agent = app.root_agent

__all__ = [
    "app",
    "create_app",
    "create_root_agent",
    "root_agent",
]
