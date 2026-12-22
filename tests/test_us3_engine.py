"""Offline evidence, concurrency, retry and arithmetic regression checks."""

import asyncio
from decimal import Decimal

import pytest
from earnings_research_agent.sub_agents import engine
from pydantic import ValidationError


def plan() -> engine.ResearchPlan:
    return engine.ResearchPlan(
        question="Revenue growth",
        filing_query="ACME revenue",
        facts=[
            engine.FactRequest(
                ticker="ACME",
                metric="Revenue",
                fiscal_year=y,
                fiscal_period="FY",
                unit="USD",
                period_start=f"{y}-01-01",
                period_end=f"{y}-12-31",
            )
            for y in (2025, 2024)
        ],
        calculations=[
            engine.Calculation(name="growth", operation="growth_percent", left=0, right=1)
        ],
    )


def payload(request: engine.FactRequest, value: str) -> dict:
    row = request.model_dump()
    row["metric_name"] = row.pop("metric")
    return {
        "facts": [
            {
                **row,
                "value": value,
                "fact_id": str(request.fiscal_year),
                "accession_number": "filing",
            }
        ]
    }


@pytest.mark.asyncio
async def test_parallel_verified_math(monkeypatch):
    started = asyncio.Event()

    async def filings(p):
        await asyncio.wait_for(started.wait(), timeout=1)
        return {
            "results": [
                {
                    "chunk_id": "chunk",
                    "accession_number": "filing",
                    "content": "Revenue discussion",
                    "source_url": "https://sec.gov/x",
                }
            ]
        }

    async def facts(p):
        started.set()
        return [payload(p.facts[0], "120"), payload(p.facts[1], "100")]

    monkeypatch.setattr(engine, "filing_retriever", filings)
    monkeypatch.setattr(engine, "quant_analyst", facts)
    memo = await engine.execute_plan(plan())
    assert memo.status == "verified"
    assert memo.calculations[0].value == Decimal("20")
    assert engine.ResearchMemo.model_validate_json(memo.model_dump_json()) == memo


@pytest.mark.asyncio
async def test_missing_evidence_bounded_refusal(monkeypatch):
    calls = []

    async def empty(p):
        calls.append(1)
        return {"error": "unavailable"}

    async def facts(p):
        return [{"facts": []} for _ in p.facts]

    monkeypatch.setattr(engine, "filing_retriever", empty)
    monkeypatch.setattr(engine, "quant_analyst", facts)
    memo = await engine.execute_plan(plan(), max_attempts=3)
    assert len(calls) == memo.attempts == 3
    assert memo.status == "refused"
    assert memo.missing_facts and not memo.calculations and not memo.facts


@pytest.mark.parametrize("value", ["0", "NaN", "Infinity"])
def test_invalid_math_and_numbers(value):
    p = plan()
    filings = {
        "results": [
            {
                "chunk_id": "x",
                "accession_number": "a",
                "content": "x",
                "source_url": "https://sec.gov/x",
            }
        ]
    }
    _, _, issues = engine.critic(
        p, filings, [payload(p.facts[0], "120"), payload(p.facts[1], value)]
    )
    assert issues


def test_ambiguous_and_wrong_period_refused():
    p = plan()
    first = payload(p.facts[0], "120")
    first["facts"].extend(payload(p.facts[0], "130")["facts"])
    second = payload(p.facts[1], "100")
    second["facts"][0]["period_start"] = "2024-10-01"
    _, _, issues = engine.critic(p, {}, [first, second])
    assert len(issues) == 3


def test_plan_rejects_bad_references():
    data = plan().model_dump()
    data["calculations"][0]["left"] = 2
    with pytest.raises(ValidationError):
        engine.ResearchPlan.model_validate(data)


@pytest.mark.asyncio
async def test_adk_workflow_replans_and_refuses_planner_failure():
    from types import SimpleNamespace

    from earnings_research_agent.sub_agents.workflow import EvidenceWorkflow, ResearchWorkflow
    from google.adk.agents import BaseAgent

    class BrokenPlanner(BaseAgent):
        async def _run_async_impl(self, ctx):
            raise ValueError("invalid model response")
            yield  # pragma: no cover

    workflow = ResearchWorkflow(
        name="research_workflow",
        sub_agents=[BrokenPlanner(name="planner"), EvidenceWorkflow(name="synthesizer")],
    )
    ctx = SimpleNamespace(session=SimpleNamespace(state={"research_plan": plan().model_dump()}))
    # Exercise custom orchestration directly; ADK lifecycle requires a full InvocationContext.
    # Substitute child run_async to avoid involving provider/session services.
    from unittest.mock import patch

    async def broken(self, context):
        raise ValueError("invalid model response")
        yield

    async def synth(self, context):
        async for event in self._run_async_impl(context):
            yield event

    with (
        patch.object(BrokenPlanner, "run_async", broken),
        patch.object(EvidenceWorkflow, "run_async", synth),
    ):
        events = [event async for event in workflow._run_async_impl(ctx)]
    memo = engine.ResearchMemo.model_validate_json(events[-1].content.parts[0].text)
    assert memo.status == "refused"
    assert ctx.session.state["research_plan"] is None


@pytest.mark.parametrize(
    "metric", ["Revenue", "revenue", "RevenueFromContractWithCustomerExcludingAssessedTax"]
)
def test_metric_aliases_resolve_to_canonical_name(metric):
    request = plan().facts[0].model_copy(update={"metric": metric}).model_dump()
    assert engine.FactRequest.model_validate(request).metric == "revenue"


def test_comparative_fact_matches_dates_not_source_reporting_year():
    p = plan()
    responses = [payload(p.facts[0], "120"), payload(p.facts[1], "100")]
    for response in responses:
        response["facts"][0]["fiscal_year"] = 2026
        response["facts"][0]["fiscal_period"] = "Q1"
    filings = {
        "results": [
            {
                "chunk_id": "chunk",
                "accession_number": "filing",
                "content": "Revenue",
                "source_url": "https://sec.gov/x",
            }
        ]
    }
    facts, numbers, issues = engine.critic(p, filings, responses)
    assert not issues
    assert numbers[0].value == Decimal("20")
    assert facts[0].request.fiscal_year == 2025
    assert facts[0].reporting_fiscal_year == 2026
    assert facts[0].reporting_fiscal_period == "Q1"


@pytest.mark.asyncio
async def test_quant_query_does_not_filter_source_reporting_year(monkeypatch):
    calls = []

    def get_facts(**kwargs):
        calls.append(kwargs)
        return {"facts": []}

    monkeypatch.setattr(engine.pipeline_tools, "get_financial_facts", get_facts)
    await engine.quant_analyst(plan())
    assert len(calls) == 2
    assert all(c["metric"] == "revenue" and "fiscal_year" not in c for c in calls)


def test_quarter_cannot_be_mislabeled_as_annual():
    request = plan().facts[0].model_dump()
    request["period_start"] = "2025-10-01"
    with pytest.raises(ValidationError):
        engine.FactRequest.model_validate(request)
