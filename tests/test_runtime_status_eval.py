"""Diagnostic evals verify evidence, rather than prose overlap or fixed cloud settings."""

import json
import subprocess
import sys

import pytest
from earnings_research_agent.evals.runtime_status import runtime_status_faithfulness
from google.adk.evaluation.eval_case import (
    IntermediateData,
    Invocation,
    InvocationEvent,
    InvocationEvents,
)
from google.adk.evaluation.eval_metrics import EvalMetric
from google.adk.evaluation.evaluator import EvalStatus
from google.genai import types

EVIDENCE = {"model": "test-model", "model_armor_enabled": False, "gcp_location": "global"}
METRIC = EvalMetric(metric_name="runtime_status_faithfulness", threshold=1.0)


def invocation(text, *, evidence=EVIDENCE, events=False):
    responses = (
        []
        if evidence is None
        else [types.FunctionResponse(name="get_runtime_status", response=evidence)]
    )
    intermediate = (
        InvocationEvents(
            invocation_events=[
                InvocationEvent(
                    author="agent",
                    content=types.Content(parts=[types.Part(function_response=response)]),
                )
                for response in responses
            ]
        )
        if events
        else IntermediateData(tool_responses=responses)
    )
    return Invocation(
        user_content=types.Content(parts=[types.Part(text="Check status")]),
        final_response=types.Content(parts=[types.Part(text=text)]),
        intermediate_data=intermediate,
    )


@pytest.mark.parametrize("events", [True, False])
def test_runtime_json_accepts_order_and_whitespace(events):
    response = json.dumps(dict(reversed(list(EVIDENCE.items()))), indent=4)
    result = runtime_status_faithfulness(METRIC, [invocation(response, events=events)])
    assert result.overall_eval_status == EvalStatus.PASSED
    assert result.overall_score == 1.0


@pytest.mark.parametrize(
    "response",
    [
        "The runtime is configured correctly.",
        "{}",
        json.dumps({**EVIDENCE, "model_armor_enabled": True}),
        json.dumps({**EVIDENCE, "model_armor_enabled": 0}),
        json.dumps({**EVIDENCE, "extra": "invented"}),
        '{"model":"wrong","model":"test-model","model_armor_enabled":false,"gcp_location":"global"}',
    ],
)
def test_runtime_json_rejects_unfaithful_or_non_json_response(response):
    result = runtime_status_faithfulness(METRIC, [invocation(response)])
    assert result.overall_eval_status == EvalStatus.FAILED


def test_missing_evidence_or_invocations_fail():
    assert runtime_status_faithfulness(METRIC, []).overall_eval_status == EvalStatus.FAILED
    actual = invocation(json.dumps(EVIDENCE), evidence=None)
    assert runtime_status_faithfulness(METRIC, [actual]).overall_eval_status == EvalStatus.FAILED
    assert (
        runtime_status_faithfulness(METRIC, [actual], []).overall_eval_status == EvalStatus.FAILED
    )


def test_adk_loads_and_executes_configured_metric():
    # ADK registry initialization changes process-wide logging. Exercise its CLI
    # loading boundary in a subprocess, as adk eval runs it in production.
    code = """
import asyncio, sys
from pathlib import Path
from google.adk.evaluation.eval_config import EvalConfig
from google.adk.evaluation.eval_case import Invocation
from google.adk.evaluation.eval_metrics import EvalMetric
from google.adk.evaluation.evaluator import EvalStatus
from google.adk.evaluation.metric_evaluator_registry import (
    MetricEvaluatorRegistry, register_custom_metrics_from_config,
)
config = EvalConfig.model_validate_json(Path(
    'earnings_research_agent/evals/test_config.json').read_text())
registry = register_custom_metrics_from_config(config, MetricEvaluatorRegistry())
evaluator = registry.get_evaluator(EvalMetric(
    metric_name='runtime_status_faithfulness', threshold=1.0))
actual = Invocation.model_validate_json(sys.stdin.read())
result = asyncio.run(evaluator.evaluate_invocations([actual]))
assert result.overall_eval_status == EvalStatus.PASSED
"""
    result = subprocess.run(  # noqa: S603 - fixed Python code and local fixture
        [sys.executable, "-c", code],
        input=invocation(json.dumps(EVIDENCE)).model_dump_json(),
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
