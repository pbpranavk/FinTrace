"""Read-only HTTP tool wrappers calling the FinTrace US2 Tool API.

Uses google-auth for optional Cloud Run service-to-service authentication.
Configure `TOOL_API_BASE_URL` (and optionally `TOOL_API_KEY`) to enable live queries.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


def _call_tool_api(path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    base_url = os.environ.get("TOOL_API_BASE_URL", "").strip().rstrip("/")
    if not base_url:
        return {
            "error": "TOOL_API_BASE_URL is not configured.",
            "configured": False,
        }

    filtered = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
    query = urllib.parse.urlencode(filtered)
    url = f"{base_url}{path}" + (f"?{query}" if query else "")

    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        return {"error": f"Unsupported TOOL_API_BASE_URL scheme: {parsed.scheme}"}

    headers = {"Accept": "application/json"}
    api_key = os.environ.get("TOOL_API_KEY", "").strip()
    if api_key:
        headers["X-API-Key"] = api_key

    try:
        if os.environ.get("TOOL_API_AUTH_MODE", "none").strip().lower() == "google":
            from google.auth.transport.requests import Request
            from google.oauth2.id_token import fetch_id_token

            if parsed.scheme != "https":
                return {"error": "Google identity authentication requires HTTPS."}
            audience = os.environ.get("TOOL_API_AUDIENCE", "").strip() or base_url
            headers["Authorization"] = f"Bearer {fetch_id_token(Request(), audience)}"
        req = urllib.request.Request(url, headers=headers, method="GET")  # noqa: S310
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310
            data: dict[str, Any] = json.loads(resp.read().decode("utf-8"))
            return data
    except urllib.error.HTTPError as exc:
        return {"error": f"Tool API returned HTTP {exc.code}.", "status_code": exc.code}
    except Exception:
        return {"error": "Tool API authentication or request failed."}


def search_sec_filings(
    query: str,
    ticker: str | None = None,
    form_type: str | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """Run hybrid semantic + keyword search across indexed SEC filings."""
    return _call_tool_api(
        "/v1/search",
        {"q": query, "ticker": ticker, "form_type": form_type, "limit": limit},
    )


def list_ingested_filings(
    ticker: str | None = None,
    form_type: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    """List SEC filings currently indexed in the FinTrace backend."""
    return _call_tool_api(
        "/v1/filings",
        {"ticker": ticker, "form_type": form_type, "limit": limit},
    )


def get_financial_facts(
    ticker: str | None = None,
    metric: str | None = None,
    fiscal_year: int | None = None,
    form_type: str | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Query normalized XBRL financial facts from BigQuery via the read-only Tool API."""
    return _call_tool_api(
        "/v1/financials",
        {
            "ticker": ticker,
            "metric": metric,
            "fiscal_year": fiscal_year,
            "form_type": form_type,
            "limit": limit,
        },
    )
