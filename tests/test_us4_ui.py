"""Offline SSE contract, privacy, cancellation, and real tool progress checks."""

import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from earnings_research_agent.sub_agents.engine import FactRequest, ResearchPlan, execute_plan
from earnings_research_agent.tools import pipeline_tools
from earnings_research_agent.ui_server import ADKResearchRuntime, create_ui_app, public_events
from fastapi.testclient import TestClient


class FakeRuntime:
    async def stream(self, question):
        yield {"type": "trace", "kind": "stage", "stage": "planner", "status": "running"}
        yield {
            "type": "memo",
            "memo": {
                "status": "refused",
                "question": question,
                "summary": "Missing evidence",
                "facts": [],
                "calculations": [],
                "filing_evidence": [],
                "missing_facts": ["Period not indexed"],
                "attempts": 2,
            },
        }


def frames(text):
    result = []
    for frame in text.split("\n\n"):
        lines = frame.splitlines()
        data = next((line[6:] for line in lines if line.startswith("data: ")), None)
        if data is not None:
            result.append(json.loads(data))
    return result


def test_stream_contract_and_browser_origin(tmp_path):
    (tmp_path / "index.html").write_text("<!doctype html><title>FinTrace</title>")
    with TestClient(create_ui_app(FakeRuntime(), static_dir=tmp_path)) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/health").json()["status"] == "ok"
        response = client.post(
            "/api/research",
            json={"question": "AAPL annual revenue"},
            headers={"Origin": "http://localhost:8080"},
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-store"
        assert [item.get("type") for item in frames(response.text)] == ["trace", "memo", None]
        assert "event: done" in response.text
        assert (
            client.post(
                "/api/research",
                json={"question": "AAPL annual revenue"},
                headers={"Origin": "https://untrusted.example"},
            ).status_code
            == 403
        )
        assert client.post("/api/research", json={"question": " "}).status_code == 422
        assert client.post("/api/research", json={"question": "x" * 4001}).status_code == 422
        assert (
            client.post(
                "/api/research", json={"question": "AAPL revenue", "session_id": "other"}
            ).status_code
            == 422
        )


def test_provider_errors_are_redacted():
    class BrokenRuntime:
        async def stream(self, question):
            raise RuntimeError("DO_NOT_EXPOSE_PROVIDER_SECRET")
            yield

    with TestClient(create_ui_app(BrokenRuntime())) as client:
        response = client.post("/api/research", json={"question": "AAPL annual revenue"})
        assert "event: error" in response.text
        assert "event: done" in response.text
        assert "DO_NOT_EXPOSE_PROVIDER_SECRET" not in response.text


def test_thoughts_and_raw_content_are_never_streamed():
    event = SimpleNamespace(
        actions=SimpleNamespace(state_delta={}),
        content=SimpleNamespace(parts=[{"thought": True, "text": "hidden"}]),
    )
    assert public_events(event) == []


@pytest.mark.asyncio
async def test_runtime_closes_runner_and_deletes_session_on_cancel(monkeypatch):
    flush = AsyncMock()
    monkeypatch.setattr("earnings_research_agent.observability.flush_traces", flush)
    closed = asyncio.Event()

    class FakeRunner:
        async def run_async(self, **kwargs):
            try:
                yield SimpleNamespace(
                    actions=SimpleNamespace(
                        state_delta={
                            "research_trace": {
                                "kind": "stage",
                                "stage": "planner",
                                "status": "running",
                            },
                        }
                    )
                )
                await asyncio.Event().wait()
            finally:
                closed.set()

    runtime = object.__new__(ADKResearchRuntime)
    runtime.sessions = SimpleNamespace(create_session=AsyncMock(), delete_session=AsyncMock())
    runtime.runner = FakeRunner()
    runtime.app_name = "test"
    events = runtime.stream("AAPL revenue")
    first = await anext(events)
    assert first["type"] == "trace"
    await events.aclose()
    assert closed.is_set()
    runtime.sessions.delete_session.assert_awaited_once()
    flush.assert_awaited_once()
    assert (
        runtime.sessions.create_session.call_args.kwargs["session_id"]
        == runtime.sessions.delete_session.call_args.kwargs["session_id"]
    )


@pytest.mark.asyncio
async def test_real_queries_emit_progress_before_completion(monkeypatch):
    events = []
    pending = asyncio.Event()

    async def observer(event):
        events.append(event)
        if len([e for e in events if e["kind"] == "tool_call"]) == 2:
            pending.set()

    def facts(**kwargs):
        return {"facts": []}

    def filings(**kwargs):
        return {"results": []}

    monkeypatch.setattr(pipeline_tools, "get_financial_facts", facts)
    monkeypatch.setattr(pipeline_tools, "search_sec_filings", filings)
    plan = ResearchPlan(
        question="AAPL revenue",
        filing_query="AAPL revenue",
        facts=[
            FactRequest(
                ticker="AAPL",
                metric="revenue",
                fiscal_year=2024,
                fiscal_period="FY",
                unit="USD",
                period_start="2023-10-01",
                period_end="2024-09-28",
            ),
        ],
    )
    memo = await execute_plan(plan, progress=observer)
    assert pending.is_set()
    assert memo.status == "refused"
    assert [e["tool"] for e in events if e["kind"] == "tool_call"] == [
        "search_sec_filings",
        "get_financial_facts",
        "search_sec_filings",
        "get_financial_facts",
    ]
    assert len([e for e in events if e["kind"] == "retry"]) == 1
    assert any(e["stage"] == "critic" and e["status"] == "failed" for e in events)


@pytest.mark.asyncio
async def test_real_adk_runner_streams_plan_tools_and_validated_memo(monkeypatch):
    from earnings_research_agent.sub_agents.workflow import EvidenceWorkflow, ResearchWorkflow
    from google.adk.agents import BaseAgent
    from google.adk.events import Event, EventActions
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService
    from google.genai import types

    plan = ResearchPlan(
        question="AAPL revenue",
        filing_query="AAPL revenue",
        facts=[
            FactRequest(
                ticker="AAPL",
                metric="revenue",
                fiscal_year=2024,
                fiscal_period="FY",
                unit="USD",
                period_start="2023-10-01",
                period_end="2024-09-28",
            ),
        ],
    )

    class FakePlanner(BaseAgent):
        async def _run_async_impl(self, ctx):
            yield Event(
                author=self.name,
                actions=EventActions(
                    state_delta={
                        "research_plan": plan.model_dump(mode="json"),
                    }
                ),
            )

    monkeypatch.setattr(
        pipeline_tools,
        "search_sec_filings",
        lambda **kw: {
            "results": [
                {
                    "chunk_id": "c1",
                    "accession_number": "a1",
                    "content": "Revenue discussion",
                    "source_url": "https://www.sec.gov/x",
                }
            ]
        },
    )
    monkeypatch.setattr(
        pipeline_tools,
        "get_financial_facts",
        lambda **kw: {
            "facts": [
                {
                    **plan.facts[0].model_dump(),
                    "metric_name": "revenue",
                    "value": 391035000000,
                    "fiscal_year": 2026,
                    "fact_id": "f1",
                    "accession_number": "a1",
                }
            ]
        },
    )
    workflow = ResearchWorkflow(
        name="test_research",
        sub_agents=[
            FakePlanner(name="planner"),
            EvidenceWorkflow(name="synthesizer"),
        ],
    )
    sessions = InMemorySessionService()
    await sessions.create_session(app_name="test", user_id="reviewer", session_id="research")
    runner = Runner(agent=workflow, app_name="test", session_service=sessions)
    published = []
    async for event in runner.run_async(
        user_id="reviewer",
        session_id="research",
        new_message=types.Content(role="user", parts=[types.Part(text="AAPL revenue")]),
    ):
        published.extend(public_events(event))
    assert any(e["type"] == "plan" for e in published)
    assert len([e for e in published if e.get("kind") == "tool_call"]) == 2
    memos = [e["memo"] for e in published if e["type"] == "memo"]
    assert len(memos) == 1 and memos[0]["status"] == "verified"


def test_explicit_public_origin_allowed_without_trusting_proxy_headers(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("UI_ALLOWED_ORIGINS", "https://fintrace.example.run.app")
    with TestClient(create_ui_app(FakeRuntime()), base_url="http://internal-backend") as client:
        response = client.post(
            "/api/research",
            json={"question": "AAPL annual revenue"},
            headers={"Origin": "https://fintrace.example.run.app"},
        )
        assert response.status_code == 200
        assert (
            client.post(
                "/api/research",
                json={"question": "AAPL annual revenue"},
                headers={"Origin": "https://untrusted.example"},
            ).status_code
            == 403
        )
