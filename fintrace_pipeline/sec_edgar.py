"""Lightweight SEC EDGAR HTTP client (free public API, zero API key required)."""

from __future__ import annotations

import logging
import time
from datetime import UTC, date, datetime
from typing import Any

import httpx

from fintrace_pipeline.models import CompanyMetadata, FilingMetadata

logger = logging.getLogger(__name__)

SEC_DATA_BASE = "https://data.sec.gov"
SEC_WWW_BASE = "https://www.sec.gov"

# Small built-in lookup for common demo tickers avoids an extra 1 MB download.
DEMO_TICKER_CIKS: dict[str, str] = {
    "AAPL": "0000320193",
    "MSFT": "0000789019",
    "GOOGL": "0001652044",
    "GOOG": "0001652044",
    "AMZN": "0001018724",
    "NVDA": "0001045810",
    "META": "0001326801",
    "TSLA": "0001318605",
    "JPM": "0000019617",
}


def _parse_date(raw: Any) -> date | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def build_archive_url(cik: str, accession_number: str, primary_document: str) -> str:
    """Build the canonical SEC EDGAR archive URL for a filing document."""
    cik_int = str(int(cik))
    acc_nodash = accession_number.replace("-", "")
    return f"{SEC_WWW_BASE}/Archives/edgar/data/{cik_int}/{acc_nodash}/{primary_document}"


def extract_company_metadata(
    submissions: dict[str, Any],
    *,
    cik: str,
    ticker: str,
    updated_at: datetime | None = None,
) -> CompanyMetadata:
    """Build a `CompanyMetadata` record from an SEC submissions JSON payload."""
    tickers = submissions.get("tickers") or []
    resolved_ticker = ticker.upper() if ticker else (str(tickers[0]).upper() if tickers else cik)
    return CompanyMetadata(
        cik=cik.zfill(10),
        ticker=resolved_ticker,
        name=str(submissions.get("name")) if submissions.get("name") else None,
        sic=str(submissions.get("sic")) if submissions.get("sic") else None,
        updated_at=updated_at or datetime.now(tz=UTC),
    )


def select_filings_from_submissions(
    submissions: dict[str, Any],
    *,
    cik: str,
    ticker: str,
    form_types: tuple[str, ...] = ("10-K", "10-Q"),
    limit: int = 1,
    accession_number: str | None = None,
) -> list[FilingMetadata]:
    """Select matching recent filings from SEC `submissions/CIK*.json` payload."""
    recent = (submissions.get("filings") or {}).get("recent") or {}
    forms: list[str] = recent.get("form") or []
    accessions: list[str] = recent.get("accessionNumber") or []
    filing_dates: list[str] = recent.get("filingDate") or []
    report_dates: list[str] = recent.get("reportDate") or []
    primary_docs: list[str] = recent.get("primaryDocument") or []

    wanted_forms = {f.upper() for f in form_types}
    padded_cik = cik.zfill(10)
    upper_ticker = ticker.upper()
    selected: list[FilingMetadata] = []

    for i, accn in enumerate(accessions):
        if i >= len(forms) or i >= len(primary_docs):
            break
        form = str(forms[i]).upper()
        if accession_number is not None:
            if accn != accession_number:
                continue
        elif form not in wanted_forms:
            continue

        primary_doc = str(primary_docs[i])
        source_url = build_archive_url(padded_cik, accn, primary_doc) if primary_doc else None
        selected.append(
            FilingMetadata(
                accession_number=accn,
                cik=padded_cik,
                ticker=upper_ticker,
                form_type=form,
                filing_date=_parse_date(filing_dates[i]) if i < len(filing_dates) else None,
                report_date=_parse_date(report_dates[i]) if i < len(report_dates) else None,
                primary_document=primary_doc or None,
                source_url=source_url,
            )
        )
        if len(selected) >= limit:
            break

    return selected


class SecEdgarClient:
    """Rate-limited HTTP client for SEC EDGAR JSON APIs and raw filing documents."""

    def __init__(
        self,
        *,
        user_agent: str,
        min_request_interval_sec: float = 0.2,
        timeout_sec: float = 30.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.user_agent = user_agent
        self.min_request_interval_sec = min_request_interval_sec
        self._last_request_ts = 0.0
        self._ticker_cache: dict[str, str] = dict(DEMO_TICKER_CIKS)
        self._client = client or httpx.Client(
            timeout=timeout_sec,
            headers={"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"},
            follow_redirects=True,
        )

    def _throttle(self) -> None:
        if self.min_request_interval_sec <= 0:
            return
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.min_request_interval_sec:
            time.sleep(self.min_request_interval_sec - elapsed)
        self._last_request_ts = time.monotonic()

    def _get(self, url: str) -> httpx.Response:
        self._throttle()
        response = self._client.get(url)
        response.raise_for_status()
        return response

    def resolve_cik(self, ticker: str) -> str:
        """Resolve a stock ticker to a 10-digit zero-padded SEC CIK."""
        upper = ticker.strip().upper()
        if upper in self._ticker_cache:
            return self._ticker_cache[upper]

        payload = self._get(f"{SEC_WWW_BASE}/files/company_tickers.json").json()
        for entry in payload.values():
            entry_ticker = str(entry.get("ticker", "")).upper()
            cik_str = str(entry.get("cik_str", "")).zfill(10)
            if entry_ticker and cik_str:
                self._ticker_cache[entry_ticker] = cik_str

        if upper not in self._ticker_cache:
            raise ValueError(f"Could not resolve SEC CIK for ticker '{upper}'.")
        return self._ticker_cache[upper]

    def fetch_submissions(self, cik: str) -> dict[str, Any]:
        """Fetch recent filings metadata from `data.sec.gov/submissions`."""
        padded = cik.zfill(10)
        return dict(self._get(f"{SEC_DATA_BASE}/submissions/CIK{padded}.json").json())

    def fetch_company_facts(self, cik: str) -> dict[str, Any]:
        """Fetch structured XBRL company facts JSON from `data.sec.gov/api/xbrl`."""
        padded = cik.zfill(10)
        return dict(self._get(f"{SEC_DATA_BASE}/api/xbrl/companyfacts/CIK{padded}.json").json())

    def fetch_filing_text(self, url: str) -> str:
        """Download raw filing HTML/text from the SEC EDGAR archive URL."""
        return self._get(url).text
