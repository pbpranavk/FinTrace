"""Strictly read-only Cloud Run tool API (`fintrace-tool-api`).

Exposes hybrid search (Cloud SQL pgvector + FTS RRF), filing metadata, and
normalized XBRL financial tables (BigQuery). Contains NO write or ingest routes.
"""

from __future__ import annotations

import logging
import secrets
from typing import Any

from fintrace_pipeline.config import PipelineSettings, get_pipeline_settings
from fintrace_pipeline.embeddings import Embedder
from fintrace_pipeline.models import (
    FilingsResponse,
    FinancialFactsResponse,
    SearchResponse,
)
from fintrace_pipeline.service_factory import build_bq_store, build_embedder, build_pg_store
from fintrace_pipeline.xbrl import list_supported_metrics

logger = logging.getLogger(__name__)


class ReadOnlyToolApiService:
    """Framework-agnostic read-only query layer backing the FastAPI routes."""

    def __init__(
        self,
        *,
        settings: PipelineSettings,
        embedder: Embedder,
        pg_store: Any,
        bq_store: Any,
    ) -> None:
        self.settings = settings
        self.embedder = embedder
        self.pg_store = pg_store
        self.bq_store = bq_store

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "fintrace-tool-api",
            "mode": "read-only",
            "bq_dataset": self.settings.bq_dataset,
            "embeddings_enabled": self.settings.embeddings_enabled,
        }

    def list_filings(
        self,
        *,
        ticker: str | None = None,
        form_type: str | None = None,
        limit: int = 20,
    ) -> FilingsResponse:
        bounded = max(1, min(limit, 100))
        norm_ticker = ticker.strip().upper() if ticker else None
        norm_form = form_type.strip().upper() if form_type else None
        filings = self.pg_store.list_filings(
            ticker=norm_ticker,
            form_type=norm_form,
            limit=bounded,
        )
        return FilingsResponse(
            ticker=norm_ticker,
            form_type=norm_form,
            count=len(filings),
            filings=filings,
        )

    def hybrid_search(
        self,
        *,
        query: str,
        ticker: str | None = None,
        form_type: str | None = None,
        limit: int = 8,
    ) -> SearchResponse:
        cleaned_query = query.strip()
        if not cleaned_query:
            raise ValueError("Search query 'q' must not be empty.")
        bounded = max(1, min(limit, 25))
        norm_ticker = ticker.strip().upper() if ticker else None
        norm_form = form_type.strip().upper() if form_type else None

        vectors = self.embedder.embed_texts([cleaned_query], task_type="RETRIEVAL_QUERY")
        query_embedding = vectors[0] if vectors else [0.0] * self.settings.embedding_dim

        results = self.pg_store.hybrid_search(
            query=cleaned_query,
            query_embedding=query_embedding,
            ticker=norm_ticker,
            form_type=norm_form,
            limit=bounded,
        )
        return SearchResponse(
            query=cleaned_query,
            ticker=norm_ticker,
            form_type=norm_form,
            count=len(results),
            results=results,
        )

    def get_financial_facts(
        self,
        *,
        ticker: str | None = None,
        metric: str | None = None,
        fiscal_year: int | None = None,
        form_type: str | None = None,
        limit: int = 100,
    ) -> FinancialFactsResponse:
        bounded = max(1, min(limit, 500))
        norm_ticker = ticker.strip().upper() if ticker else None
        norm_metric = metric.strip().lower() if metric else None
        norm_form = form_type.strip().upper() if form_type else None

        facts = self.bq_store.query_financial_facts(
            ticker=norm_ticker,
            metric=norm_metric,
            fiscal_year=fiscal_year,
            form_type=norm_form,
            limit=bounded,
        )
        return FinancialFactsResponse(
            ticker=norm_ticker,
            metric=norm_metric,
            fiscal_year=fiscal_year,
            form_type=norm_form,
            count=len(facts),
            facts=facts,
        )

    def get_supported_metrics(self) -> dict[str, list[str]]:
        return {"metrics": list_supported_metrics()}


def _check_optional_api_key(expected: str | None, provided: str | None) -> bool:
    if not expected:
        return True
    if not provided:
        return False
    return secrets.compare_digest(expected, provided)


def create_api_app(
    settings: PipelineSettings | None = None,
    *,
    embedder: Embedder | None = None,
    pg_store: Any | None = None,
    bq_store: Any | None = None,
) -> Any:
    """Create the strictly read-only FastAPI app for Cloud Run (`--factory`)."""
    from fastapi import FastAPI, Header, HTTPException, Query

    resolved = settings or get_pipeline_settings()
    logging.basicConfig(level=resolved.log_level)

    service = ReadOnlyToolApiService(
        settings=resolved,
        embedder=embedder or build_embedder(resolved),
        pg_store=pg_store or build_pg_store(resolved),
        bq_store=bq_store or build_bq_store(resolved),
    )

    app = FastAPI(
        title="FinTrace Read-Only Tool API",
        version="0.1.0",
        description=(
            "Read-only API exposing hybrid SEC filing search (pgvector + FTS RRF) "
            "and normalized XBRL financial tables (BigQuery)."
        ),
    )

    def _authorize(x_api_key: str | None) -> None:
        if not _check_optional_api_key(resolved.tool_api_key, x_api_key):
            raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key.")

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return service.health()

    @app.get("/v1/filings")
    def list_filings(
        ticker: str | None = Query(default=None),
        form_type: str | None = Query(default=None),
        limit: int = Query(default=20, ge=1, le=100),
        x_api_key: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _authorize(x_api_key)
        return service.list_filings(ticker=ticker, form_type=form_type, limit=limit).model_dump(
            mode="json"
        )

    @app.get("/v1/search")
    def search(
        q: str = Query(..., min_length=1),
        ticker: str | None = Query(default=None),
        form_type: str | None = Query(default=None),
        limit: int = Query(default=8, ge=1, le=25),
        x_api_key: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _authorize(x_api_key)
        try:
            response = service.hybrid_search(
                query=q, ticker=ticker, form_type=form_type, limit=limit
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return response.model_dump(mode="json")

    @app.get("/v1/financials")
    def financials(
        ticker: str | None = Query(default=None),
        metric: str | None = Query(default=None),
        fiscal_year: int | None = Query(default=None),
        form_type: str | None = Query(default=None),
        limit: int = Query(default=100, ge=1, le=500),
        x_api_key: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _authorize(x_api_key)
        return service.get_financial_facts(
            ticker=ticker,
            metric=metric,
            fiscal_year=fiscal_year,
            form_type=form_type,
            limit=limit,
        ).model_dump(mode="json")

    @app.get("/v1/financials/metrics")
    def metrics(x_api_key: str | None = Header(default=None)) -> dict[str, list[str]]:
        _authorize(x_api_key)
        return service.get_supported_metrics()

    return app
