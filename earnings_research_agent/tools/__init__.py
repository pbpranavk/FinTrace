"""Tool registry for the FinTrace Earnings Research Agent."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from earnings_research_agent.tools.pipeline_tools import (
    get_financial_facts,
    list_ingested_filings,
    search_sec_filings,
)
from earnings_research_agent.tools.system_tools import get_runtime_status


def build_tools() -> list[Callable[..., Any]]:
    """Return tool callables exposed to `root_agent`."""
    return [
        get_runtime_status,
        search_sec_filings,
        list_ingested_filings,
        get_financial_facts,
    ]


__all__ = [
    "build_tools",
    "get_financial_facts",
    "get_runtime_status",
    "list_ingested_filings",
    "search_sec_filings",
]
