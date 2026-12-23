"""Budget boundaries, isolation, missing usage, and fail-closed eval results."""

import json
from types import SimpleNamespace

import pytest
from earnings_research_agent.config import Settings
from earnings_research_agent.observability import BUDGET_KEY, RunBudgetPlugin, TokenBudgetExceeded
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from scripts.eval_gate import results_pass


async def context(plugin):
    state = {}
    await plugin.before_run_callback(
        invocation_context=SimpleNamespace(session=SimpleNamespace(state=state))
    )
    return SimpleNamespace(state=state)


@pytest.mark.asyncio
async def test_budget_reserves_and_blocks_retries_and_resets():
    plugin = RunBudgetPlugin(Settings(run_token_budget=10000, max_model_calls=1))
    ctx = await context(plugin)
    request = LlmRequest(model="gemini-3.5-flash", contents=[])
    await plugin.before_model_callback(callback_context=ctx, llm_request=request)
    assert request.config.max_output_tokens == 4096
    assert request.config.candidate_count == 1
    await plugin.after_model_callback(callback_context=ctx, llm_response=LlmResponse())
    with pytest.raises(TokenBudgetExceeded):
        await plugin.before_model_callback(callback_context=ctx, llm_request=request)
    other = await context(plugin)
    await plugin.before_model_callback(callback_context=other, llm_request=request)
    assert other.state[BUDGET_KEY]["calls"] == 1
    assert ctx.state[BUDGET_KEY]["blocked"]


@pytest.mark.asyncio
async def test_budget_blocks_before_first_call_and_rejects_media():
    plugin = RunBudgetPlugin(Settings(run_token_budget=1))
    ctx = await context(plugin)
    with pytest.raises(TokenBudgetExceeded):
        await plugin.before_model_callback(callback_context=ctx, llm_request=LlmRequest())
    assert ctx.state[BUDGET_KEY]["calls"] == 0
    plugin = RunBudgetPlugin(Settings())
    ctx = await context(plugin)
    with pytest.raises(TokenBudgetExceeded):
        await plugin.before_model_callback(
            callback_context=ctx,
            llm_request=LlmRequest(
                contents=[
                    types.Content(parts=[types.Part.from_bytes(data=b"a", mime_type="image/png")])
                ]
            ),
        )


@pytest.mark.asyncio
async def test_actual_usage_tripwire():
    plugin = RunBudgetPlugin(Settings(run_token_budget=10))
    ctx = await context(plugin)
    with pytest.raises(TokenBudgetExceeded):
        await plugin.after_model_callback(
            callback_context=ctx,
            llm_response=LlmResponse(
                usage_metadata=types.GenerateContentResponseUsageMetadata(total_token_count=11)
            ),
        )


@pytest.mark.asyncio
async def test_structured_planner_schema_is_budgeted_without_mutating_request():
    from earnings_research_agent.sub_agents.engine import ResearchPlan

    plugin = RunBudgetPlugin(Settings())
    ctx = await context(plugin)
    config = types.GenerateContentConfig(response_schema=ResearchPlan)
    request = LlmRequest(model="gemini-3.5-flash", config=config)
    await plugin.before_model_callback(callback_context=ctx, llm_request=request)
    assert request.config is config
    assert request.config.response_schema is ResearchPlan
    assert ctx.state[BUDGET_KEY]["calls"] == 1
    schema_size = len(json.dumps(ResearchPlan.model_json_schema()).encode())
    assert ctx.state[BUDGET_KEY]["reserved"] > schema_size + 4096


@pytest.mark.asyncio
async def test_structured_planner_schema_still_respects_token_cap():
    from earnings_research_agent.sub_agents.engine import ResearchPlan

    plugin = RunBudgetPlugin(Settings(run_token_budget=1))
    ctx = await context(plugin)
    request = LlmRequest(config=types.GenerateContentConfig(response_schema=ResearchPlan))
    with pytest.raises(TokenBudgetExceeded):
        await plugin.before_model_callback(callback_context=ctx, llm_request=request)
    assert ctx.state[BUDGET_KEY]["calls"] == 0


@pytest.mark.parametrize(
    "output,expected,passed",
    [
        ("Overall Eval Status: PASSED", 1, True),
        ("Overall Eval Status: FAILED", 1, False),
        ("Overall Eval Status: PASSED", 2, False),
        ("", 1, False),
        ("Overall Eval Status: NOT_EVALUATED", 1, False),
    ],
)
def test_eval_gate(output, expected, passed):
    assert results_pass(output, expected) is passed


def test_golden_set_adk_schema():
    from pathlib import Path

    from google.adk.evaluation.eval_set import EvalSet

    evalset = EvalSet.model_validate_json(
        Path("earnings_research_agent/evals/golden_set.evalset.json").read_text()
    )
    assert len({case.eval_id for case in evalset.eval_cases}) == 3


def test_trace_setup_disables_content_without_cloud_credentials(monkeypatch):
    import os

    from earnings_research_agent.observability import configure_tracing

    monkeypatch.setenv("ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS", "true")
    monkeypatch.setenv("OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT", "true")
    configure_tracing(Settings(cloud_trace_enabled=False))
    assert os.environ["ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"] == "false"
    assert os.environ["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] == "false"
    with pytest.raises(ValueError, match="GOOGLE_CLOUD_PROJECT"):
        configure_tracing(Settings(cloud_trace_enabled=True, gcp_project=None))


@pytest.mark.asyncio
async def test_real_adk_structured_planner_with_budget_returns_verified_aapl_memo(monkeypatch):
    from earnings_research_agent.sub_agents.engine import FactRequest, ResearchPlan
    from earnings_research_agent.sub_agents.workflow import build_research_workflow
    from earnings_research_agent.tools import pipeline_tools
    from google.adk.apps import App
    from google.adk.models.base_llm import BaseLlm
    from google.adk.runners import Runner
    from google.adk.sessions import InMemorySessionService

    plan = ResearchPlan(
        question="AAPL FY2024 revenue",
        filing_query="AAPL FY2024 revenue",
        facts=[
            FactRequest(
                ticker="AAPL",
                metric="revenue",
                fiscal_year=2024,
                fiscal_period="FY",
                unit="USD",
                period_start="2023-10-01",
                period_end="2024-09-28",
            )
        ],
    )
    observed = []

    class StructuredModel(BaseLlm):
        async def generate_content_async(self, llm_request, stream=False):
            # Use ADK's real LlmAgent preprocessing, not a fake planner bypass.
            assert llm_request.config.response_schema is ResearchPlan
            assert llm_request.config.max_output_tokens == 4096
            observed.append(llm_request)
            yield LlmResponse(
                content=types.Content(
                    role="model", parts=[types.Part(text=plan.model_dump_json())]
                ),
                usage_metadata=types.GenerateContentResponseUsageMetadata(total_token_count=100),
            )

    workflow = build_research_workflow("gemini-3.5-flash")
    workflow.sub_agents[0].model = StructuredModel(model="gemini-3.5-flash")
    monkeypatch.setattr(
        pipeline_tools,
        "search_sec_filings",
        lambda **kw: {
            "results": [
                {
                    "chunk_id": "c1",
                    "accession_number": "a1",
                    "content": "Revenue",
                    "source_url": "https://www.sec.gov/x",
                }
            ],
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
                    "value": 100,
                    "fact_id": "f1",
                    "accession_number": "a1",
                }
            ],
        },
    )
    sessions = InMemorySessionService()
    await sessions.create_session(app_name="test", user_id="user", session_id="research")
    runner = Runner(
        app=App(name="test", root_agent=workflow, plugins=[RunBudgetPlugin(Settings())]),
        session_service=sessions,
    )
    try:
        events = [
            event
            async for event in runner.run_async(
                user_id="user",
                session_id="research",
                new_message=types.Content(
                    role="user", parts=[types.Part(text="AAPL FY2024 revenue")]
                ),
            )
        ]
    finally:
        await runner.close()
    memos = [
        event.actions.state_delta["research_memo"]
        for event in events
        if "research_memo" in event.actions.state_delta
        and event.actions.state_delta["research_memo"]
    ]
    assert len(observed) == 1
    assert memos[-1]["status"] == "verified"
    assert memos[-1]["attempts"] == 1


def test_cloud_trace_attaches_to_existing_sdk_provider_once(monkeypatch):
    from unittest.mock import MagicMock

    from earnings_research_agent import observability
    from opentelemetry.sdk.trace import TracerProvider

    provider = TracerProvider()
    processor = MagicMock()
    exporter = MagicMock()
    monkeypatch.setattr(observability, "_cloud_trace_provider", None)
    monkeypatch.setattr(observability.trace, "get_tracer_provider", lambda: provider)
    monkeypatch.setattr("opentelemetry.exporter.cloud_trace.CloudTraceSpanExporter", exporter)
    factory = MagicMock(return_value=processor)
    monkeypatch.setattr("opentelemetry.sdk.trace.export.BatchSpanProcessor", factory)
    settings = Settings(cloud_trace_enabled=True, gcp_project="test-project")
    observability.configure_tracing(settings)
    observability.configure_tracing(settings)
    exporter.assert_called_once_with(project_id="test-project")
    factory.assert_called_once()
    assert observability._cloud_trace_provider is provider
    provider.shutdown()


@pytest.mark.asyncio
async def test_cloud_trace_flush_is_bounded_and_export_errors_are_redacted(monkeypatch, caplog):
    from unittest.mock import MagicMock

    from earnings_research_agent import observability

    provider = SimpleNamespace(force_flush=MagicMock(return_value=True))
    monkeypatch.setattr(observability, "_cloud_trace_provider", provider)
    await observability.flush_traces()
    provider.force_flush.assert_called_once_with(timeout_millis=5000)
    provider.force_flush.side_effect = RuntimeError("DO_NOT_LOG_EXPORTER_CREDENTIAL")
    await observability.flush_traces()
    assert "Cloud Trace flush failed: RuntimeError" in caplog.text
    assert "DO_NOT_LOG_EXPORTER_CREDENTIAL" not in caplog.text
