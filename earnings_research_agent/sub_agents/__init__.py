"""Registry for the bounded earnings research workflow."""

from typing import Any


def build_sub_agents(model: str = "gemini-3.5-flash", **callbacks: Any) -> list[Any]:
    from earnings_research_agent.sub_agents.workflow import build_research_workflow

    return [build_research_workflow(model, **callbacks)]


__all__ = ["build_sub_agents"]
