"""Validate ADK evaluation config and smoke evalset JSON schemas."""

from __future__ import annotations

import json
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parent.parent / "earnings_research_agent" / "evals"


def test_eval_config_schema() -> None:
    config = json.loads((EVALS_DIR / "test_config.json").read_text(encoding="utf-8"))
    assert "criteria" in config
    assert "tool_trajectory_avg_score" in config["criteria"]
    assert 0.0 <= config["criteria"]["tool_trajectory_avg_score"] <= 1.0


def test_smoke_evalset_schema() -> None:
    evalset = json.loads((EVALS_DIR / "smoke.evalset.json").read_text(encoding="utf-8"))
    assert evalset["eval_set_id"] == "fintrace_smoke_eval"
    assert len(evalset["eval_cases"]) >= 1

    case = evalset["eval_cases"][0]
    assert case["eval_id"]
    turn = case["conversation"][0]
    assert turn["user_content"]["parts"][0]["text"]
    assert turn["intermediate_data"]["tool_uses"][0]["name"] == "get_runtime_status"
    assert case["session_input"]["app_name"] == "earnings_research_agent"
