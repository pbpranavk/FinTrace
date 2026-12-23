"""Per-invocation operational traces; never model thought text or credential values."""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import Any

ProgressCallback = Callable[[dict[str, Any]], Awaitable[None]]
progress_callback: ContextVar[ProgressCallback | None] = ContextVar(
    "research_progress", default=None
)


async def report(kind: str, stage: str, **details: Any) -> None:
    callback = progress_callback.get()
    if callback:
        await callback({"kind": kind, "stage": stage, **details})
