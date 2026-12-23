"""Evaluate diagnostic JSON against the actual tool result, without a model judge."""

from __future__ import annotations

import json
from typing import Any

from google.adk.evaluation.eval_case import (
    ConversationScenario,
    Invocation,
    get_all_tool_responses,
)
from google.adk.evaluation.eval_metrics import EvalMetric
from google.adk.evaluation.evaluator import EvalStatus, EvaluationResult, PerInvocationResult


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON key")
        result[key] = value
    return result


def runtime_status_faithfulness(
    eval_metric: EvalMetric,
    actual_invocations: list[Invocation],
    expected_invocations: list[Invocation] | None = None,
    conversation_scenario: ConversationScenario | None = None,
) -> EvaluationResult:
    """Require every response field and value to match get_runtime_status exactly.

    JSON key order and whitespace are ignored. Missing/extra fields, wrong types,
    duplicate keys, missing tool evidence, and non-JSON output fail closed.
    """
    del eval_metric, conversation_scenario
    if not actual_invocations or (
        expected_invocations is not None and len(expected_invocations) != len(actual_invocations)
    ):
        return EvaluationResult(overall_score=0.0, overall_eval_status=EvalStatus.FAILED)
    results = []
    for index, actual in enumerate(actual_invocations):
        passed = False
        responses = [
            response
            for response in get_all_tool_responses(actual.intermediate_data)
            if response.name == "get_runtime_status"
        ]
        parts = actual.final_response.parts if actual.final_response else []
        text = "".join(part.text or "" for part in parts or [] if not part.thought)
        try:
            reported = json.loads(text, object_pairs_hook=_unique_object)
            if len(responses) == 1 and isinstance(responses[0].response, dict):
                evidence = responses[0].response
                passed = (
                    bool(evidence)
                    and isinstance(reported, dict)
                    and json.dumps(reported, sort_keys=True) == json.dumps(evidence, sort_keys=True)
                )
        except (ValueError, TypeError):
            pass
        results.append(
            PerInvocationResult(
                actual_invocation=actual,
                expected_invocation=expected_invocations[index] if expected_invocations else None,
                score=float(passed),
                eval_status=EvalStatus.PASSED if passed else EvalStatus.FAILED,
            )
        )
    return EvaluationResult(
        overall_score=sum(result.score or 0.0 for result in results) / len(results),
        overall_eval_status=(
            EvalStatus.PASSED
            if all(result.score == 1.0 for result in results)
            else EvalStatus.FAILED
        ),
        per_invocation_results=results,
    )
