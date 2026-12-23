"""Same-origin React/FastAPI service with bounded, isolated ADK runs over SSE."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import aclosing, asynccontextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from earnings_research_agent.sub_agents.engine import ResearchMemo, ResearchPlan

logger = logging.getLogger(__name__)


class ResearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=8, max_length=4000)

    @field_validator("question", mode="before")
    @classmethod
    def strip_question(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value


class ResearchRuntime(Protocol):
    def stream(self, question: str) -> AsyncIterator[dict[str, Any]]: ...


def public_events(event: Any) -> list[dict[str, Any]]:
    """Expose validated artifacts and operational facts, never model reasoning text."""
    delta = event.actions.state_delta
    events: list[dict[str, Any]] = []
    if trace := delta.get("research_trace"):
        events.append({"type": "trace", **trace})
    if raw_plan := delta.get("research_plan"):
        try:
            plan = ResearchPlan.model_validate(raw_plan)
            events.append({"type": "plan", "plan": plan.model_dump(mode="json")})
        except ValidationError:
            pass
    if raw_memo := delta.get("research_memo"):
        memo = ResearchMemo.model_validate(raw_memo)
        events.append({"type": "memo", "memo": memo.model_dump(mode="json")})
    # Plain model content, including thought parts and reasoning signatures, is excluded.
    return events


class ADKResearchRuntime:
    def __init__(self) -> None:
        from google.adk.runners import Runner
        from google.adk.sessions import InMemorySessionService

        from earnings_research_agent.agent import app

        self.sessions = InMemorySessionService()
        self.runner = Runner(app=app, session_service=self.sessions)
        self.app_name = app.name

    async def stream(self, question: str) -> AsyncIterator[dict[str, Any]]:
        from google.genai import types

        # No client-supplied identity/session IDs: requests cannot read each other's state.
        user_id, session_id = uuid4().hex, uuid4().hex
        await self.sessions.create_session(
            app_name=self.app_name,
            user_id=user_id,
            session_id=session_id,
        )
        try:
            async with aclosing(
                self.runner.run_async(
                    user_id=user_id,
                    session_id=session_id,
                    new_message=types.Content(role="user", parts=[types.Part(text=question)]),
                )
            ) as events:
                async for event in events:
                    for public in public_events(event):
                        yield public
        finally:
            from earnings_research_agent.observability import flush_traces

            try:
                await self.sessions.delete_session(
                    app_name=self.app_name,
                    user_id=user_id,
                    session_id=session_id,
                )
            finally:
                await flush_traces()


def create_ui_app(
    runtime: ResearchRuntime | None = None,
    static_dir: Path | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.runtime = runtime or ADKResearchRuntime()
        yield

    app = FastAPI(title="FinTrace Research Desk", lifespan=lifespan, docs_url=None, redoc_url=None)
    # Also permits direct ASGI test transports with an injected runtime.
    if runtime:
        app.state.runtime = runtime

    @app.middleware("http")
    async def browser_security(request: Request, call_next: Any) -> Any:
        origin = request.headers.get("origin")
        allowed = {
            "http://localhost:8080",
            "http://127.0.0.1:8080",
            str(request.base_url).rstrip("/"),
        }
        allowed.update(
            value.strip()
            for value in os.environ.get("UI_ALLOWED_ORIGINS", "").split(",")
            if value.strip()
        )
        if os.environ.get("APP_ENV", "local") != "production":
            allowed.update({"http://localhost:5173", "http://127.0.0.1:5173"})
        if request.url.path.startswith("/api/") and origin and origin not in allowed:
            return JSONResponse({"detail": "Origin not allowed"}, status_code=403)
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "img-src 'self' data:; connect-src 'self'; font-src 'self'; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'self'"
        )
        return response

    @app.get("/api/health")
    @app.get("/healthz", include_in_schema=False)
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "fintrace-research-ui"}

    @app.post("/api/research")
    async def research(body: ResearchRequest, request: Request) -> StreamingResponse:
        async def stream() -> AsyncIterator[str]:
            queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=64)

            async def produce() -> None:
                seen_memo = False
                try:
                    async with asyncio.timeout(240):
                        async with aclosing(app.state.runtime.stream(body.question)) as events:
                            async for item in events:
                                seen_memo |= item.get("type") == "memo"
                                await queue.put(item)
                    if not seen_memo:
                        await queue.put(
                            {
                                "type": "error",
                                "message": (
                                    "No validated memo returned. Try a financial research question "
                                    "with explicit dates."
                                ),
                            }
                        )
                except TimeoutError:
                    await queue.put(
                        {
                            "type": "error",
                            "message": (
                                "Research exceeded the time limit. Try fewer metrics "
                                "or a narrower period."
                            ),
                        }
                    )
                except Exception:
                    logger.exception("Research invocation failed")
                    await queue.put(
                        {
                            "type": "error",
                            "message": (
                                "Research could not complete. Check the backend logs or try again."
                            ),
                        }
                    )
                finally:
                    current = asyncio.current_task()
                    if current is not None and not current.cancelling():
                        await queue.put(None)

            task = asyncio.create_task(produce())
            sequence = 0
            try:
                yield ": connected\n\n"
                while not await request.is_disconnected():
                    try:
                        item = await asyncio.wait_for(queue.get(), timeout=10)
                    except TimeoutError:
                        yield ": heartbeat\n\n"
                        continue
                    sequence += 1
                    if item is None:
                        yield f"id: {sequence}\nevent: done\ndata: {{}}\n\n"
                        break
                    item["timestamp"] = datetime.now(UTC).isoformat()
                    yield f"id: {sequence}\nevent: {item['type']}\ndata: {json.dumps(item)}\n\n"
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
            },
        )

    directory = static_dir or Path(os.environ.get("UI_STATIC_DIR", "/app/frontend/dist"))
    if (directory / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=directory / "assets"), name="assets")

    @app.get("/")
    async def index() -> FileResponse:
        if not (directory / "index.html").is_file():
            raise HTTPException(503, "Build the frontend with npm run build first.")
        return FileResponse(directory / "index.html", headers={"Cache-Control": "no-store"})

    return app
