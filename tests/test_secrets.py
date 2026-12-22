"""Unit tests for the GCP Secret Manager service wrapper."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from earnings_research_agent.secrets import SecretManagerService, SecretResolutionError


def _fake_secret_response(value: str) -> SimpleNamespace:
    return SimpleNamespace(payload=SimpleNamespace(data=value.encode("utf-8")))


def test_get_secret_from_gcp_and_cache() -> None:
    client = MagicMock()
    client.access_secret_version.return_value = _fake_secret_response("super-secret")

    service = SecretManagerService(project_id="fintrace-dev", enabled=True, client=client)

    first = service.get_secret("sec-api-key")
    second = service.get_secret("sec-api-key")

    assert first == "super-secret"
    assert second == "super-secret"
    client.access_secret_version.assert_called_once_with(
        request={"name": "projects/fintrace-dev/secrets/sec-api-key/versions/latest"}
    )


def test_get_secret_from_gcp_requires_project_id() -> None:
    service = SecretManagerService(project_id=None, enabled=True, client=MagicMock())
    with pytest.raises(SecretResolutionError, match="GOOGLE_CLOUD_PROJECT"):
        service.get_secret("sec-api-key")


def test_get_secret_from_gcp_wraps_client_errors() -> None:
    client = MagicMock()
    client.access_secret_version.side_effect = RuntimeError("permission denied")
    service = SecretManagerService(project_id="fintrace-dev", enabled=True, client=client)

    with pytest.raises(SecretResolutionError, match="permission denied"):
        service.get_secret("sec-api-key")


def test_get_secret_from_gcp_optional_returns_none_on_error() -> None:
    client = MagicMock()
    client.access_secret_version.side_effect = RuntimeError("not found")
    service = SecretManagerService(project_id="fintrace-dev", enabled=True, client=client)

    assert service.get_secret("missing-key", required=False) is None


def test_get_secret_local_env_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEC_API_KEY", "local-token")
    service = SecretManagerService(enabled=False)

    assert service.get_secret("sec-api-key") == "local-token"


def test_get_secret_local_env_missing_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MISSING_SECRET", raising=False)
    service = SecretManagerService(enabled=False)

    with pytest.raises(SecretResolutionError, match="MISSING_SECRET"):
        service.get_secret("missing-secret")


def test_preload_returns_resolved_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FIRST_KEY", "one")
    monkeypatch.setenv("SECOND_KEY", "two")
    service = SecretManagerService(enabled=False)

    assert service.preload(["first-key", "second-key"]) == {
        "first-key": "one",
        "second-key": "two",
    }
    service.clear_cache()
