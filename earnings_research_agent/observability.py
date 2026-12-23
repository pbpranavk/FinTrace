"""Invocation-wide token reservations and content-free Cloud Trace export."""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.genai import types
from opentelemetry import trace
from pydantic import BaseModel

from earnings_research_agent.config import Settings

logger = logging.getLogger(__name__)
BUDGET_KEY = "temp:fintrace_budget"
_cloud_trace_provider: Any = None


def _budget_payload(llm_request: LlmRequest) -> str:
    """Count a JSON schema without changing ADK's live structured-output config."""
    config = llm_request.config
    schema = config.response_schema if config else None
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        # ADK stores the Pydantic class here for planner output validation. The
        # class cannot be JSON-serialized, but its schema belongs in the budget.
        normalized = config.model_copy(update={"response_schema": schema.model_json_schema()})
        llm_request = llm_request.model_copy(update={"config": normalized})
    return llm_request.model_dump_json(exclude={"tools_dict"}, exclude_none=True)


class TokenBudgetExceeded(RuntimeError):
    """No further generation is permitted for this invocation."""


class RunBudgetPlugin(BasePlugin):
    """Reserve input bytes + maximum output before every text-only model call.

    Reservations are never refunded, including provider failures and retries. UTF-8
    bytes deliberately overestimate ordinary text tokens; this is an application
    guardrail, not a provider billing quota. Media and remote caches are refused.
    """

    def __init__(self, settings: Settings) -> None:
        super().__init__(name="fintrace_run_budget")
        self.settings = settings

    async def before_run_callback(self, *, invocation_context: Any) -> None:
        invocation_context.session.state[BUDGET_KEY] = {
            "reserved": 0,
            "calls": 0,
            "actual": 0,
            "blocked": False,
        }

    async def before_model_callback(
        self, *, callback_context: CallbackContext, llm_request: LlmRequest
    ) -> None:
        budget = callback_context.state[BUDGET_KEY]
        config = llm_request.config or types.GenerateContentConfig()
        llm_request.config = config
        config.candidate_count = 1
        config.max_output_tokens = min(
            config.max_output_tokens or self.settings.max_output_tokens,
            self.settings.max_output_tokens,
        )
        # Only inline text/function payloads have a bounded byte reservation.
        payload = _budget_payload(llm_request)
        unsupported = any(
            marker in payload for marker in ('"inline_data"', '"file_data"', '"cached_content"')
        )
        reservation = len(payload.encode("utf-8")) + config.max_output_tokens + 1024
        if (
            unsupported
            or budget["blocked"]
            or budget["calls"] >= self.settings.max_model_calls
            or budget["reserved"] + reservation > self.settings.run_token_budget
        ):
            budget["blocked"] = True
            trace.get_current_span().set_attribute("fintrace.budget.blocked", True)
            logger.warning(
                "fintrace_budget_blocked calls=%d reserved=%d", budget["calls"], budget["reserved"]
            )
            raise TokenBudgetExceeded("Per-run token budget exhausted or unsupported payload.")
        budget["reserved"] += reservation
        budget["calls"] += 1
        span = trace.get_current_span()
        span.set_attribute("fintrace.tokens.reserved", budget["reserved"])
        span.set_attribute("fintrace.model.calls", budget["calls"])

    async def after_model_callback(
        self, *, callback_context: CallbackContext, llm_response: LlmResponse
    ) -> None:
        budget = callback_context.state[BUDGET_KEY]
        usage = llm_response.usage_metadata
        if usage and usage.total_token_count is not None:
            budget["actual"] += usage.total_token_count
            trace.get_current_span().set_attribute("fintrace.tokens.actual", budget["actual"])
            if budget["actual"] > self.settings.run_token_budget:
                budget["blocked"] = True
                raise TokenBudgetExceeded("Provider usage exceeded the per-run token budget.")


def configure_tracing(settings: Settings) -> None:
    """Install one process-wide exporter, also covering ADK Runner in the React API."""
    os.environ["ADK_CAPTURE_MESSAGE_CONTENT_IN_SPANS"] = "false"
    os.environ["OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT"] = "false"
    if not settings.cloud_trace_enabled:
        return
    if not settings.gcp_project:
        raise ValueError("GOOGLE_CLOUD_PROJECT is required for Cloud Trace.")
    global _cloud_trace_provider
    from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = trace.get_tracer_provider()
    if provider is _cloud_trace_provider:
        return
    if isinstance(provider, trace.ProxyTracerProvider):
        provider = TracerProvider(resource=Resource.create({"service.name": settings.app_name}))
        trace.set_tracer_provider(provider)
    if not isinstance(provider, TracerProvider):
        raise RuntimeError("Cloud Trace requires an OpenTelemetry SDK TracerProvider.")
    provider.add_span_processor(
        BatchSpanProcessor(CloudTraceSpanExporter(project_id=settings.gcp_project))
    )
    _cloud_trace_provider = provider


async def flush_traces() -> None:
    """Export ended spans before Cloud Run suspends CPU after an SSE request."""
    if _cloud_trace_provider is not None:
        try:
            flushed = await asyncio.to_thread(
                _cloud_trace_provider.force_flush, timeout_millis=5000
            )
            if not flushed:
                logger.warning("Cloud Trace flush timed out")
        except Exception as error:
            # Export failure must not replace a validated memo or leak exporter credentials.
            logger.warning("Cloud Trace flush failed: %s", type(error).__name__)
