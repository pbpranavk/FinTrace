"""Tool registry for the FinTrace Earnings Research Agent."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from earnings_research_agent.tools.system_tools import get_runtime_status


def build_tools() -> list[Callable[..., Any]]:
    """Return tool callables exposed to `root_agent`."""
    return [get_runtime_status]


__all__ = ["build_tools", "get_runtime_status"]
