"""Typed domain models shared across ingestion workers and read-only tool APIs."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class CompanyMetadata(BaseModel):
    """Normalized company row stored in BigQuery."""

    model_config = ConfigDict(frozen=True)

    cik: str
    ticker: str
    name: str | None = None
    sic: str | None = None
    updated_at: datetime


class FilingMetadata(BaseModel):
    """Normalized SEC filing metadata shared by Cloud SQL and BigQuery."""

    model_config = ConfigDict(frozen=True)

    accession_number: str
    cik: str
    ticker: str
    form_type: str
    filing_date: date | None = None
    report_date: date | None = None
    primary_document: str | None = None
    source_url: str | None = None
    gcs_raw_uri: str | None = None
    chunk_count: int = 0
    ingested_at: datetime | None = None


class FilingChunk(BaseModel):
    """Chunked narrative text ready for pgvector + full-text indexing."""

    model_config = ConfigDict(frozen=True)

    chunk_id: str
    accession_number: str
    cik: str
    ticker: str
    form_type: str
    filing_date: date | None = None
    section: str = "filing_body"
    chunk_index: int
    content: str
    source_url: str | None = None
    gcs_raw_uri: str | None = None


class FinancialFact(BaseModel):
    """Normalized XBRL financial fact row loaded into BigQuery."""

    model_config = ConfigDict(frozen=True)

    fact_id: str
    accession_number: str
    cik: str
    ticker: str
    form_type: str | None = None
    taxonomy: str
    tag: str
    metric_name: str
    value: float
    unit: str
    fiscal_year: int | None = None
    fiscal_period: str | None = None
    period_start: date | None = None
    period_end: date | None = None
    filed_date: date | None = None
    frame: str | None = None
    ingested_at: datetime


class IngestionRequest(BaseModel):
    """Trigger payload accepted by Pub/Sub push worker and manual demo endpoint."""

    ticker: str | None = None
    cik: str | None = None
    form_types: tuple[str, ...] = ("10-K", "10-Q")
    limit: int = Field(default=1, ge=1, le=5)
    accession_number: str | None = None
    gcs_raw_uri: str | None = None
    force: bool = False


class IngestionResult(BaseModel):
    """Outcome summary returned after ingesting one or more filings."""

    ticker: str
    cik: str
    filings_processed: int = 0
    filings_skipped: int = 0
    chunks_indexed: int = 0
    facts_loaded: int = 0
    gcs_uris: list[str] = Field(default_factory=list)
    accession_numbers: list[str] = Field(default_factory=list)
    details: list[dict[str, Any]] = Field(default_factory=list)


class SearchResultItem(BaseModel):
    """Single grounded hit from hybrid pgvector + PostgreSQL FTS search."""

    chunk_id: str
    accession_number: str
    ticker: str
    form_type: str
    filing_date: date | None = None
    section: str
    chunk_index: int
    content: str
    source_url: str | None = None
    gcs_raw_uri: str | None = None
    vector_rank: int | None = None
    fts_rank: int | None = None
    rrf_score: float


class SearchResponse(BaseModel):
    """Response payload for `GET /v1/search`."""

    query: str
    ticker: str | None = None
    form_type: str | None = None
    count: int
    results: list[SearchResultItem]


class FilingsResponse(BaseModel):
    """Response payload for `GET /v1/filings`."""

    ticker: str | None = None
    form_type: str | None = None
    count: int
    filings: list[FilingMetadata]


class FinancialFactsResponse(BaseModel):
    """Response payload for `GET /v1/financials`."""

    ticker: str | None = None
    metric: str | None = None
    fiscal_year: int | None = None
    form_type: str | None = None
    count: int
    facts: list[FinancialFact]
