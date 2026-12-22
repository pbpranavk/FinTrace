"""Google Cloud Secret Manager wrapper with local environment fallback."""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from typing import Any

from earnings_research_agent.config import Settings

logger = logging.getLogger(__name__)


class SecretResolutionError(RuntimeError):
    """Raised when a required secret cannot be resolved."""


class SecretManagerService:
    """Fetches and caches secrets from GCP Secret Manager or local env vars.

    When `enabled=True`, secrets are resolved exclusively from Secret Manager
    using Application Default Credentials so misconfigured cloud environments
    fail loudly rather than silently falling back to stale local values.
    """

    def __init__(
        self,
        *,
        project_id: str | None = None,
        enabled: bool = False,
        client: Any | None = None,
    ) -> None:
        self.project_id = project_id
        self.enabled = enabled
        self._client = client
        self._cache: dict[tuple[str, str], str] = {}

    def _get_client(self) -> Any:
        if self._client is None:
            from google.cloud import secretmanager

            self._client = secretmanager.SecretManagerServiceClient()
        return self._client

    def _secret_resource_name(self, secret_id: str, version: str) -> str:
        if not self.project_id:
            raise SecretResolutionError(
                "GOOGLE_CLOUD_PROJECT must be set to access GCP Secret Manager."
            )
        return f"projects/{self.project_id}/secrets/{secret_id}/versions/{version}"

    def get_secret(
        self,
        secret_id: str,
        *,
        version: str = "latest",
        env_var: str | None = None,
        required: bool = True,
    ) -> str | None:
        """Return the secret value, caching successful lookups in memory."""
        cache_key = (secret_id, version)
        if cache_key in self._cache:
            return self._cache[cache_key]

        if self.enabled:
            name = self._secret_resource_name(secret_id, version)
            try:
                response = self._get_client().access_secret_version(request={"name": name})
                value: str = response.payload.data.decode("utf-8")
            except SecretResolutionError:
                raise
            except Exception as exc:
                message = (
                    f"Failed to fetch secret '{secret_id}' (version={version}) from GCP: {exc}"
                )
                if required:
                    raise SecretResolutionError(message) from exc
                logger.warning(message)
                return None
            self._cache[cache_key] = value
            return value

        lookup_env = env_var or secret_id.upper().replace("-", "_")
        local_value = os.environ.get(lookup_env)
        if local_value is None or local_value == "":
            if required:
                raise SecretResolutionError(
                    f"Secret '{secret_id}' is unavailable: USE_SECRET_MANAGER is false "
                    f"and environment variable '{lookup_env}' is not set."
                )
            return None

        self._cache[cache_key] = local_value
        return local_value

    def preload(self, secret_ids: Sequence[str], *, required: bool = True) -> dict[str, str]:
        """Fetch and cache a sequence of secrets, returning resolved values."""
        loaded: dict[str, str] = {}
        for secret_id in secret_ids:
            value = self.get_secret(secret_id, required=required)
            if value is not None:
                loaded[secret_id] = value
        return loaded

    def clear_cache(self) -> None:
        """Clear all cached secret values."""
        self._cache.clear()


def build_secret_manager(settings: Settings) -> SecretManagerService:
    """Create a `SecretManagerService` wired from runtime `Settings`."""
    return SecretManagerService(
        project_id=settings.gcp_project,
        enabled=settings.use_secret_manager,
    )
