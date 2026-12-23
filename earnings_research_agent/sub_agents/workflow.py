"""ADK planning followed by deterministic evidence verification and synthesis."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import suppress
from typing import Any

from google.adk.agents import BaseAgent, LlmAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.genai import types
from pydantic import ValidationError

from earnings_research_agent.sub_agents.engine import ResearchMemo, ResearchPlan, execute_plan
from earnings_research_agent.tools.financial_metrics import CORE_US_GAAP_TAGS


class EvidenceWorkflow(BaseAgent):
    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        try:
            plan = ResearchPlan.model_validate(ctx.session.state.get("research_plan"))
            queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(maxsize=64)

            async def run() -> ResearchMemo:
                try:
                    return await execute_plan(plan, progress=queue.put)
                finally:
                    current = asyncio.current_task()
                    if current is not None and not current.cancelling():
                        await queue.put(None)

            task = asyncio.create_task(run())
            try:
                while (trace := await queue.get()) is not None:
                    yield Event(
                        author=trace["stage"],
                        actions=EventActions(state_delta={"research_trace": trace}),
                    )
                memo = await task
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        except ValidationError:
            memo = ResearchMemo(
                status="refused",
                question="Research request",
                summary="Unable to answer: the request needs an explicit, valid research plan.",
                missing_facts=["Specify ticker, metrics, units and exact fiscal periods"],
                attempts=0,
            )
        yield Event(
            author=self.name,
            content=types.Content(role="model", parts=[types.Part(text=memo.model_dump_json())]),
            actions=EventActions(state_delta={"research_memo": memo.model_dump(mode="json")}),
        )


class ResearchWorkflow(BaseAgent):
    """Reset per-turn state and bound planner failures before evidence execution."""

    async def _run_async_impl(self, ctx: InvocationContext) -> AsyncGenerator[Event, None]:
        ctx.session.state["research_plan"] = None
        ctx.session.state["research_memo"] = None
        for attempt in range(1, 3):
            yield Event(
                author="planner",
                actions=EventActions(
                    state_delta={
                        "research_trace": {
                            "kind": "stage",
                            "stage": "planner",
                            "status": "running",
                            "attempt": attempt,
                        },
                    }
                ),
            )
            try:
                async with asyncio.timeout(60):
                    async for event in self.sub_agents[0].run_async(ctx):
                        # Persist planner state but never expose a draft as the final answer.
                        if event.actions.state_delta:
                            ctx.session.state.update(event.actions.state_delta)
                        event.content = None
                        yield event
                ResearchPlan.model_validate(ctx.session.state.get("research_plan"))
                break
            except Exception:
                # Provider failures and invalid model JSON must fail closed.
                ctx.session.state["research_plan"] = None
                yield Event(
                    author="planner",
                    actions=EventActions(
                        state_delta={
                            "research_trace": {
                                "kind": "stage",
                                "stage": "planner",
                                "status": "failed",
                                "attempt": attempt,
                            },
                        }
                    ),
                )
        async for event in self.sub_agents[1].run_async(ctx):
            yield event


def build_research_workflow(model: str, **callbacks: Any) -> ResearchWorkflow:
    planner = LlmAgent(
        name="planner",
        model=model,
        description="Translate the current request into explicit evidence requirements.",
        instruction=(
            "Plan only the CURRENT user request. Never invent missing scope. Produce a plan "
            "with all facts needed to answer the entire request. Canonical metric names: "
            + ", ".join(CORE_US_GAAP_TAGS)
            + ". Use revenue for revenue, never a raw XBRL tag. "
            "Use exact "
            "ticker, fiscal year/period, unit, period_start (null for instant facts), period_end. "
            "Specify calculations by zero-based fact indices. If scope is missing, output an "
            "empty facts list so validation refuses it. Do not answer the question yourself."
        ),
        output_schema=ResearchPlan,
        output_key="research_plan",
        disallow_transfer_to_parent=True,
        disallow_transfer_to_peers=True,
        **callbacks,
    )
    return ResearchWorkflow(
        name="research_workflow",
        description="Required workflow for all financial research and calculations.",
        sub_agents=[planner, EvidenceWorkflow(name="synthesizer")],
    )
