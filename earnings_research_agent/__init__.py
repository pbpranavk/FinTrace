"""FinTrace Earnings Research Agent package (ADK entry point).

Uses lazy attribute resolution (PEP 562) so importing lightweight submodules
such as `config`, `secrets`, `model_armor`, or `tools` does not trigger ADK
initialization or secret preloading until `app` or `root_agent` is accessed.
"""

from __future__ import annotations

from typing import Any

__all__ = ["app", "root_agent"]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from earnings_research_agent import agent

        return getattr(agent, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    return sorted(list(globals()) + __all__)
