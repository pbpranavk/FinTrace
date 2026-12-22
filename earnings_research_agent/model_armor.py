"""Google Cloud Model Armor screening service and ADK callback/plugin helpers."""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from earnings_research_agent.config import Settings

logger = logging.getLogger(__name__)

PROMPT_BLOCKED_MESSAGE = (
    "Your request was blocked by security screening policies. "
    "Please rephrase and avoid prompt-injection or sensitive content."
)
RESPONSE_BLOCKED_MESSAGE = (
    "The generated response was withheld by security screening policies."
)


@dataclass(frozen=True)
class ModelArmorResult:
    """Outcome of a Model Armor sanitization check."""

    allowed: bool
    filter_match_state: str = "NO_MATCH_FOUND"
    reason: str | None = None
    text: str | None = None


def _enum_name(value: Any) -> str:
    if hasattr(value, "name"):
        return str(value.name)
    return str(value)


def _extract_text_from_contents(contents: Any) -> str:
    """Extract concatenated text from the latest user content in an ADK `LlmRequest`."""
    if not contents:
        return ""
    last = contents[-1]
    parts = getattr(last, "parts", None) or []
    texts = [part.text for part in parts if getattr(part, "text", None)]
    return "\n".join(texts).strip()


def _extract_text_from_llm_response(llm_response: Any) -> str:
    """Extract concatenated text from an ADK `LlmResponse`."""
    content = getattr(llm_response, "content", None)
    if content is None:
        return ""
    parts = getattr(content, "parts", None) or []
    texts = [part.text for part in parts if getattr(part, "text", None)]
    return "\n".join(texts).strip()


def _make_text_llm_response(text: str) -> Any:
    """Construct an ADK `LlmResponse` containing a single text part."""
    from google.adk.models.llm_response import LlmResponse
    from google.genai import types

    return LlmResponse(
        content=types.Content(
            role="model",
            parts=[types.Part.from_text(text=text)],
        )
    )


class ModelArmorService:
    """Screens prompts and responses using Google Cloud Model Armor."""

    def __init__(
        self,
        *,
        enabled: bool = False,
        location: str = "us-central1",
        prompt_template: str | None = None,
        response_template: str | None = None,
        fail_closed: bool = True,
        client: Any | None = None,
    ) -> None:
        self.enabled = enabled
        self.location = location
        self.prompt_template = prompt_template
        self.response_template = response_template
        self.fail_closed = fail_closed
        self._client = client

    @property
    def api_endpoint(self) -> str:
        """Regional Model Armor API endpoint."""
        return f"modelarmor.{self.location}.rep.googleapis.com"

    def _get_client(self) -> Any:
        if self._client is None:
            from google.api_core.client_options import ClientOptions
            from google.cloud import modelarmor_v1

            self._client = modelarmor_v1.ModelArmorClient(
                transport="rest",
                client_options=ClientOptions(api_endpoint=self.api_endpoint),
            )
        return self._client

    def _evaluate_sanitization_response(
        self,
        response: Any,
        *,
        original_text: str,
        label: str,
    ) -> ModelArmorResult:
        result = response.sanitization_result
        invocation_state = _enum_name(getattr(result, "invocation_result", "SUCCESS"))
        if invocation_state not in {"SUCCESS", "InvocationResult.SUCCESS", "1"}:
            reason = f"Model Armor {label} screening incomplete: {invocation_state}"
            logger.warning(reason)
            return ModelArmorResult(
                allowed=not self.fail_closed,
                filter_match_state="SCREENING_INCOMPLETE",
                reason=reason,
                text=original_text if not self.fail_closed else None,
            )

        match_state = _enum_name(getattr(result, "filter_match_state", "NO_MATCH_FOUND"))
        if match_state == "MATCH_FOUND":
            reason = f"Model Armor flagged {label} content."
            logger.warning(reason)
            return ModelArmorResult(
                allowed=False,
                filter_match_state=match_state,
                reason=reason,
                text=None,
            )

        return ModelArmorResult(
            allowed=True,
            filter_match_state=match_state,
            text=original_text,
        )

    def sanitize_user_prompt(self, text: str) -> ModelArmorResult:
        """Screen an incoming user prompt or untrusted text payload."""
        if not self.enabled or not self.prompt_template or not text.strip():
            return ModelArmorResult(allowed=True, text=text)

        try:
            from google.cloud import modelarmor_v1

            request = modelarmor_v1.SanitizeUserPromptRequest(
                name=self.prompt_template,
                user_prompt_data=modelarmor_v1.DataItem(text=text),
            )
            response = self._get_client().sanitize_user_prompt(request=request)
            return self._evaluate_sanitization_response(
                response, original_text=text, label="prompt"
            )
        except Exception as exc:
            reason = f"Model Armor prompt screening failed: {exc}"
            logger.exception(reason)
            return ModelArmorResult(
                allowed=not self.fail_closed,
                filter_match_state="ERROR",
                reason=reason,
                text=text if not self.fail_closed else None,
            )

    def sanitize_model_response(self, text: str) -> ModelArmorResult:
        """Screen an outgoing model response before returning it to the user."""
        if not self.enabled or not self.response_template or not text.strip():
            return ModelArmorResult(allowed=True, text=text)

        try:
            from google.cloud import modelarmor_v1

            request = modelarmor_v1.SanitizeModelResponseRequest(
                name=self.response_template,
                model_response_data=modelarmor_v1.DataItem(text=text),
            )
            response = self._get_client().sanitize_model_response(request=request)
            return self._evaluate_sanitization_response(
                response, original_text=text, label="response"
            )
        except Exception as exc:
            reason = f"Model Armor response screening failed: {exc}"
            logger.exception(reason)
            return ModelArmorResult(
                allowed=not self.fail_closed,
                filter_match_state="ERROR",
                reason=reason,
                text=text if not self.fail_closed else None,
            )

    def build_before_model_callback(
        self,
        *,
        blocked_message: str = PROMPT_BLOCKED_MESSAGE,
    ) -> Callable[..., Any]:
        """Return an ADK `before_model_callback` enforcing prompt screening."""

        def _before_model_callback(callback_context: Any, llm_request: Any) -> Any | None:
            del callback_context  # reserved for future audit logging / session tagging
            prompt_text = _extract_text_from_contents(getattr(llm_request, "contents", None))
            verdict = self.sanitize_user_prompt(prompt_text)
            if not verdict.allowed:
                return _make_text_llm_response(blocked_message)
            return None

        return _before_model_callback

    def build_after_model_callback(
        self,
        *,
        blocked_message: str = RESPONSE_BLOCKED_MESSAGE,
    ) -> Callable[..., Any]:
        """Return an ADK `after_model_callback` enforcing response screening."""

        def _after_model_callback(callback_context: Any, llm_response: Any) -> Any | None:
            del callback_context  # reserved for future audit logging / session tagging
            response_text = _extract_text_from_llm_response(llm_response)
            verdict = self.sanitize_model_response(response_text)
            if not verdict.allowed:
                return _make_text_llm_response(blocked_message)
            return None

        return _after_model_callback


def build_model_armor_service(settings: Settings) -> ModelArmorService:
    """Create a `ModelArmorService` wired from runtime `Settings`."""
    settings.validate_model_armor_config()
    return ModelArmorService(
        enabled=settings.model_armor_enabled,
        location=settings.model_armor_location,
        prompt_template=settings.model_armor_prompt_template,
        response_template=settings.model_armor_response_template,
        fail_closed=settings.model_armor_fail_closed,
    )


def build_model_armor_plugin(settings: Settings) -> Any | None:
    """Optionally construct ADK's native `ModelArmorPlugin` when installed and enabled."""
    if not settings.model_armor_enabled:
        return None
    settings.validate_model_armor_config()

    from google.adk.integrations.model_armor import ModelArmorConfig, ModelArmorPlugin

    config = ModelArmorConfig(
        prompt_template_name=settings.model_armor_prompt_template,
        response_template_name=settings.model_armor_response_template,
        block_on_screening_failure=settings.model_armor_fail_closed,
    )
    return ModelArmorPlugin(config=config)
