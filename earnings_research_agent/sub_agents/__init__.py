"""Specialized sub-agents for the FinTrace Earnings Research Agent.

Future user stories add domain sub-agents here (for example SEC filing analysis,
earnings transcript synthesis, and quantitative metric comparison) and register
them in `build_sub_agents()`.
"""

from __future__ import annotations

from typing import Any


def build_sub_agents() -> list[Any]:
    """Return the ordered list of sub-agents attached to `root_agent`."""
    return []


__all__ = ["build_sub_agents"]
