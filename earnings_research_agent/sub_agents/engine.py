"""Bounded, evidence-first research stages independent of model arithmetic."""

from __future__ import annotations

import asyncio
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from earnings_research_agent.sub_agents.progress import ProgressCallback, progress_callback, report
from earnings_research_agent.tools import pipeline_tools
from earnings_research_agent.tools.financial_metrics import canonical_metric


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class FactRequest(StrictModel):
    ticker: str = Field(min_length=1)
    metric: str = Field(min_length=1)
    fiscal_year: int = Field(ge=1900, le=2200)
    fiscal_period: Literal["FY", "Q1", "Q2", "Q3", "Q4"]
    unit: str = Field(min_length=1)
    period_start: str | None = None
    period_end: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")

    @field_validator("metric")
    @classmethod
    def normalize_metric(cls, value: str) -> str:
        return canonical_metric(value)

    @model_validator(mode="after")
    def validate_dates(self) -> FactRequest:
        end = date.fromisoformat(self.period_end)
        instant_metrics = {
            "total_assets",
            "total_liabilities",
            "stockholders_equity",
            "cash_and_equivalents",
            "long_term_debt",
        }
        if self.metric in instant_metrics:
            if self.period_start is not None:
                raise ValueError("Instant facts must have a null period_start")
        else:
            if self.period_start is None:
                raise ValueError("Duration facts require an exact start date")
            days = (end - date.fromisoformat(self.period_start)).days + 1
            lower, upper = (330, 380) if self.fiscal_period == "FY" else (75, 105)
            if not lower <= days <= upper:
                raise ValueError(
                    "Date range does not match the requested annual or quarterly period"
                )
        return self


class Calculation(StrictModel):
    name: str = Field(min_length=1)
    operation: Literal["difference", "ratio", "growth_percent"]
    left: int = Field(ge=0)
    right: int = Field(ge=0)


class ResearchPlan(StrictModel):
    question: str = Field(min_length=1)
    filing_query: str = Field(min_length=1)
    facts: list[FactRequest] = Field(min_length=1, max_length=12)
    calculations: list[Calculation] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def valid_indices(self) -> ResearchPlan:
        if any(max(c.left, c.right) >= len(self.facts) for c in self.calculations):
            raise ValueError("Calculation references an unknown fact")
        return self


class VerifiedFact(StrictModel):
    request: FactRequest
    value: Decimal
    fact_id: str = Field(min_length=1)
    accession_number: str = Field(min_length=1)
    reporting_fiscal_year: int | None = None
    reporting_fiscal_period: str | None = None


class CheckedNumber(StrictModel):
    name: str
    value: Decimal
    unit: str
    fact_ids: list[str]


class ResearchMemo(StrictModel):
    status: Literal["verified", "refused"]
    question: str
    summary: str
    facts: list[VerifiedFact] = Field(default_factory=list)
    calculations: list[CheckedNumber] = Field(default_factory=list)
    filing_evidence: list[dict[str, Any]] = Field(default_factory=list)
    missing_facts: list[str] = Field(default_factory=list)
    attempts: int = Field(ge=0, le=3)

    @model_validator(mode="after")
    def consistent_status(self) -> ResearchMemo:
        if self.status == "verified" and (self.missing_facts or not self.facts):
            raise ValueError("Verified memo requires complete evidence")
        if self.status == "refused" and (not self.missing_facts or self.calculations):
            raise ValueError("Refusal requires reasons and must not publish calculations")
        return self


async def _query_tool(
    stage: str,
    tool: str,
    arguments: dict[str, Any],
    query: Any,
) -> dict[str, Any]:
    await report("tool_call", stage, tool=tool, arguments=arguments, status="running")
    try:
        result: dict[str, Any] = await asyncio.to_thread(query, **arguments)
        if not isinstance(result, dict):
            raise ValueError("Malformed tool response")
        rows = result.get("facts", result.get("results", []))
        count = len(rows) if isinstance(rows, list) else 0
        await report(
            "tool_result",
            stage,
            tool=tool,
            status="failed" if result.get("error") else "completed",
            count=count,
        )
        return result
    except Exception:
        await report("tool_result", stage, tool=tool, status="failed")
        raise


async def filing_retriever(plan: ResearchPlan) -> dict[str, Any]:
    return await _query_tool(
        "filing_retriever",
        "search_sec_filings",
        {"query": plan.filing_query},
        pipeline_tools.search_sec_filings,
    )


async def quant_analyst(plan: ResearchPlan) -> list[dict[str, Any]]:
    return list(
        await asyncio.gather(
            *(
                _query_tool(
                    "quant_analyst",
                    "get_financial_facts",
                    {"ticker": f.ticker, "metric": f.metric, "limit": 500},
                    pipeline_tools.get_financial_facts,
                )
                for f in plan.facts
            )
        )
    )


def critic(
    plan: ResearchPlan,
    filings: dict[str, Any],
    responses: list[dict[str, Any]],
) -> tuple[list[VerifiedFact], list[CheckedNumber], list[str]]:
    """Reject missing, conflicting or mismatched facts; recompute all numbers in Python."""
    issues: list[str] = []
    verified: list[VerifiedFact] = []
    hits = filings.get("results", [])
    if filings.get("error") or not isinstance(hits, list) or not hits:
        issues.append("Filing evidence unavailable")
    elif any(
        not isinstance(h, dict)
        or not all(h.get(k) for k in ("chunk_id", "accession_number", "content", "source_url"))
        for h in hits
    ):
        issues.append("Filing evidence lacks citations")
    for request, response in zip(plan.facts, responses, strict=True):
        rows = response.get("facts", [])
        matches = []
        if isinstance(rows, list) and len(rows) < 500 and not response.get("error"):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                if (
                    str(row.get("ticker", "")).upper() == request.ticker.upper()
                    and row.get("metric_name") == request.metric
                    and row.get("unit") == request.unit
                    and row.get("period_end") == request.period_end
                    and row.get("period_start") == request.period_start
                ):
                    matches.append(row)
        try:
            if not matches:
                raise ValueError("missing fact")
            values = {Decimal(str(r["value"])) for r in matches}
            if len(values) != 1 or not all(v.is_finite() for v in values):
                raise ValueError("conflicting or nonfinite values")
            row = matches[0]
            verified.append(
                VerifiedFact(
                    request=request,
                    value=next(iter(values)),
                    fact_id=row["fact_id"],
                    accession_number=row["accession_number"],
                    reporting_fiscal_year=row.get("fiscal_year"),
                    reporting_fiscal_period=row.get("fiscal_period"),
                )
            )
        except (ValueError, KeyError, ArithmeticError, TypeError):
            reason = (
                "Tool API error"
                if response.get("error")
                else "Fact query reached its row limit"
                if isinstance(rows, list) and len(rows) >= 500
                else "No exact date/unit match"
                if not matches
                else "Conflicting or invalid source values"
            )
            issues.append(f"{reason}: {request.model_dump_json()}")
    numbers: list[CheckedNumber] = []
    if issues:
        return verified, numbers, issues
    for calc in plan.calculations:
        left, right = verified[calc.left], verified[calc.right]
        if (
            left.request.ticker.upper() != right.request.ticker.upper()
            or left.request.unit != right.request.unit
            or (
                calc.operation == "growth_percent"
                and (
                    left.request.metric != right.request.metric
                    or left.request.fiscal_period != right.request.fiscal_period
                )
            )
        ):
            issues.append(f"Incompatible operands: {calc.name}")
            continue
        try:
            if calc.operation == "difference":
                value, unit = left.value - right.value, left.request.unit
            elif calc.operation == "ratio":
                value, unit = left.value / right.value, "ratio"
            else:
                value = (left.value - right.value) / abs(right.value) * 100
                unit = "%"
            numbers.append(
                CheckedNumber(
                    name=calc.name, value=value, unit=unit, fact_ids=[left.fact_id, right.fact_id]
                )
            )
        except ArithmeticError:
            issues.append(f"Undefined calculation: {calc.name}")
    return verified, numbers, issues


def synthesizer(
    plan: ResearchPlan,
    filings: dict[str, Any],
    facts: list[VerifiedFact],
    numbers: list[CheckedNumber],
    issues: list[str],
    attempts: int,
) -> ResearchMemo:
    """Publish only structured, verified claims; no model-written unsupported narrative."""
    return ResearchMemo(
        status="refused" if issues else "verified",
        question=plan.question,
        summary=(
            "Unable to answer: required evidence could not be verified."
            if issues
            else "Requested facts and calculations verified against indexed SEC evidence."
        ),
        facts=[] if issues else facts,
        calculations=[] if issues else numbers,
        filing_evidence=[] if issues else filings["results"],
        missing_facts=issues,
        attempts=attempts,
    )


async def execute_plan(
    plan: ResearchPlan,
    max_attempts: int = 2,
    *,
    progress: ProgressCallback | None = None,
) -> ResearchMemo:
    token = progress_callback.set(progress)
    try:
        return await _execute_plan(plan, max_attempts)
    finally:
        progress_callback.reset(token)


async def _execute_plan(plan: ResearchPlan, max_attempts: int) -> ResearchMemo:
    if not 1 <= max_attempts <= 3:
        raise ValueError("max_attempts must be between 1 and 3")
    for attempt in range(1, max_attempts + 1):
        await report("stage", "retrieval", status="running", attempt=attempt)
        try:
            async with asyncio.timeout(30):
                filings, responses = await asyncio.gather(
                    filing_retriever(plan), quant_analyst(plan)
                )
            await report("stage", "critic", status="running", attempt=attempt)
            facts, numbers, issues = critic(plan, filings, responses)
        except (ValueError, TypeError, KeyError, OSError, AttributeError):
            filings, facts, numbers = {}, [], []
            issues = ["Evidence query failed or returned malformed data"]
        await report(
            "stage",
            "critic",
            status="failed" if issues else "completed",
            attempt=attempt,
            issues=issues,
        )
        if not issues:
            break
        if attempt < max_attempts:
            await report("retry", "critic", status="running", attempt=attempt + 1)
    await report("stage", "synthesizer", status="running")
    return synthesizer(plan, filings, facts, numbers, issues, attempt)
