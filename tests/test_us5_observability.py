"""Budget boundaries, isolation, missing usage, and fail-closed eval results."""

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
