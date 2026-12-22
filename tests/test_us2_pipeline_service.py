"""Offline unit tests for US2 ingestion orchestration, stores, and read-only tool APIs."""

from __future__ import annotations

import base64
import json
from datetime import UTC, date, datetime
from typing import Any
from unittest.mock import MagicMock

import pytest
from earnings_research_agent.tools import (
    build_tools,
    get_financial_facts,
    list_ingested_filings,
    search_sec_filings,
)
from fintrace_pipeline.api_app import ReadOnlyToolApiService
from fintrace_pipeline.config import PipelineSettings
from fintrace_pipeline.embeddings import DeterministicHashEmbedder
from fintrace_pipeline.ingest import IngestionPipeline, parse_pubsub_push_envelope
from fintrace_pipeline.models import (
    FilingChunk,
    FilingMetadata,
    FinancialFact,
    IngestionRequest,
    SearchResultItem,
)
from fintrace_pipeline.pg_store import build_hybrid_rrf_query, format_pgvector
from fintrace_pipeline.storage import parse_gcs_uri
from fintrace_pipeline.worker_app import IngestionWorkerService


def test_pipeline_settings_defaults_and_cloud_sql_dsn() -> None:
    settings = PipelineSettings.from_env(
        {
            "GOOGLE_CLOUD_PROJECT": "fintrace-demo",
            "CLOUD_SQL_INSTANCE_CONNECTION_NAME": "fintrace-demo:us-central1:pg",
            "PG_USER": "app",
            "PG_DATABASE": "fin",
            "ALLOWED_TICKERS": "aapl, msft",
        }
    )
    assert settings.gcs_raw_bucket == "fintrace-demo-fintrace-sec-raw"
    assert settings.allowed_tickers == ("AAPL", "MSFT")
    assert "/cloudsql/fintrace-demo:us-central1:pg" in settings.build_pg_dsn()


def test_parse_pubsub_push_envelope_direct_and_gcs_event() -> None:
    direct_data = base64.b64encode(
        json.dumps({"ticker": "AAPL", "form_types": ["10-K"], "limit": 1}).encode()
    ).decode()
    direct_req = parse_pubsub_push_envelope({"message": {"data": direct_data}})
    assert direct_req.ticker == "AAPL"
    assert direct_req.form_types == ("10-K",)

    gcs_data = base64.b64encode(
        json.dumps(
            {"bucket": "demo-bucket", "name": "raw/MSFT/10-Q/0000789019-24-000099.htm"}
        ).encode()
    ).decode()
    gcs_req = parse_pubsub_push_envelope(
        {
            "message": {
                "data": gcs_data,
                "attributes": {"eventType": "OBJECT_FINALIZE"},
            }
        }
    )
    assert gcs_req.ticker == "MSFT"
    assert gcs_req.form_types == ("10-Q",)
    assert gcs_req.accession_number == "0000789019-24-000099"
    assert gcs_req.gcs_raw_uri == "gs://demo-bucket/raw/MSFT/10-Q/0000789019-24-000099.htm"


def test_parse_pubsub_push_envelope_rejects_bad_data() -> None:
    with pytest.raises(ValueError, match="missing 'message'"):
        parse_pubsub_push_envelope({})
    with pytest.raises(ValueError, match="decode"):
        parse_pubsub_push_envelope({"message": {"data": "not-base64!!!"}})


def test_parse_gcs_uri_validation() -> None:
    assert parse_gcs_uri("gs://my-bucket/raw/aapl.htm") == ("my-bucket", "raw/aapl.htm")
    with pytest.raises(ValueError, match="Invalid GCS URI"):
        parse_gcs_uri("https://example.com/file")


def test_hybrid_rrf_query_builder_and_pgvector_format() -> None:
    sql = build_hybrid_rrf_query(has_ticker=True, has_form_type=True, candidate_limit=30)
    assert "FULL OUTER JOIN fts_ranked" in sql
    assert "websearch_to_tsquery" in sql
    assert "embedding <=> %(embedding)s::vector" in sql
    assert "ticker = %(ticker)s" in sql
    assert "form_type = %(form_type)s" in sql
    assert format_pgvector([0.5, -0.25]) == "[0.50000000,-0.25000000]"


def test_ingestion_pipeline_end_to_end_with_fakes() -> None:
    settings = PipelineSettings(
        gcp_project="demo-proj",
        gcs_raw_bucket="demo-bucket",
        chunk_size=200,
        chunk_overlap=40,
        max_chunks_per_filing=5,
        min_fiscal_year=2022,
    )

    sec_client = MagicMock()
    sec_client.resolve_cik.return_value = "0000320193"
    sec_client.fetch_submissions.return_value = {
        "name": "Apple Inc.",
        "sic": "3571",
        "tickers": ["AAPL"],
        "filings": {
            "recent": {
                "form": ["10-K"],
                "accessionNumber": ["0000320193-24-000123"],
                "filingDate": ["2024-11-01"],
                "reportDate": ["2024-09-28"],
                "primaryDocument": ["aapl.htm"],
            }
        },
    }
    sec_client.fetch_filing_text.return_value = (
        "<html><body><p>Item 7. MD&A. Services gross margin expanded sharply.</p></body></html>"
    )
    sec_client.fetch_company_facts.return_value = {
        "facts": {
            "us-gaap": {
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            {
                                "accn": "0000320193-24-000123",
                                "val": 93736000000,
                                "form": "10-K",
                                "fy": 2024,
                                "fp": "FY",
                                "end": "2024-09-28",
                                "filed": "2024-11-01",
                            }
                        ]
                    }
                }
            }
        }
    }

    storage = MagicMock()
    storage.upload_text.return_value = "gs://demo-bucket/raw/AAPL/10-K/0000320193-24-000123.htm"
    storage.upload_json.return_value = "gs://demo-bucket/companyfacts/CIK0000320193.json"

    pg_store = MagicMock()
    pg_store.filing_exists.return_value = False
    pg_store.upsert_filing_and_chunks.side_effect = lambda _f, chunks, _e: len(chunks)

    bq_store = MagicMock()
    bq_store.upsert_financial_facts.side_effect = lambda facts: len(facts)

    pipeline = IngestionPipeline(
        settings=settings,
        sec_client=sec_client,
        storage=storage,
        embedder=DeterministicHashEmbedder(dim=8),
        pg_store=pg_store,
        bq_store=bq_store,
    )

    worker = IngestionWorkerService(settings=settings, pipeline=pipeline)
    raw_msg = base64.b64encode(json.dumps({"ticker": "AAPL", "form_types": ["10-K"]}).encode())
    result = worker.handle_pubsub_envelope({"message": {"data": raw_msg.decode()}})

    assert result.filings_processed == 1
    assert result.chunks_indexed == 1
    assert result.facts_loaded == 1
    assert result.accession_numbers == ["0000320193-24-000123"]
    bq_store.upsert_company.assert_called_once()
    bq_store.upsert_filings.assert_called_once()
    bq_store.upsert_financial_facts.assert_called_once()

    # Second run with filing already indexed skips without re-fetching filing body.
    pg_store.filing_exists.return_value = True
    skipped = pipeline.run(IngestionRequest(ticker="AAPL", form_types=("10-K",)))
    assert skipped.filings_skipped == 1
    assert skipped.filings_processed == 0


def test_read_only_tool_api_service_queries() -> None:
    settings = PipelineSettings(gcp_project="demo-proj", embedding_dim=8)
    sample_filing = FilingMetadata(
        accession_number="0000320193-24-000123",
        cik="0000320193",
        ticker="AAPL",
        form_type="10-K",
        filing_date=date(2024, 11, 1),
        chunk_count=12,
    )
    sample_hit = SearchResultItem(
        chunk_id="c1",
        accession_number="0000320193-24-000123",
        ticker="AAPL",
        form_type="10-K",
        filing_date=date(2024, 11, 1),
        section="Item 7",
        chunk_index=0,
        content="Services gross margin expanded.",
        vector_rank=1,
        fts_rank=2,
        rrf_score=0.032522,
    )
    sample_fact = FinancialFact(
        fact_id="f1",
        accession_number="0000320193-24-000123",
        cik="0000320193",
        ticker="AAPL",
        form_type="10-K",
        taxonomy="us-gaap",
        tag="NetIncomeLoss",
        metric_name="net_income",
        value=93736000000.0,
        unit="USD",
        fiscal_year=2024,
        fiscal_period="FY",
        ingested_at=datetime(2024, 11, 2, tzinfo=UTC),
    )

    pg_store: Any = MagicMock()
    pg_store.list_filings.return_value = [sample_filing]
    pg_store.hybrid_search.return_value = [sample_hit]

    bq_store: Any = MagicMock()
    bq_store.query_financial_facts.return_value = [sample_fact]

    api = ReadOnlyToolApiService(
        settings=settings,
        embedder=DeterministicHashEmbedder(dim=8),
        pg_store=pg_store,
        bq_store=bq_store,
    )

    assert api.health()["mode"] == "read-only"
    assert api.list_filings(ticker="aapl").count == 1
    assert api.hybrid_search(query="services margin", ticker="aapl").results[0].chunk_id == "c1"
    assert api.get_financial_facts(ticker="aapl", metric="NET_INCOME").facts[0].value == 93736000000
    assert "revenue" in api.get_supported_metrics()["metrics"]
    with pytest.raises(ValueError, match="empty"):
        api.hybrid_search(query="   ")

    # Verify chunk model compatibility & agent tool registry wiring
    assert (
        FilingChunk(
            chunk_id="c1",
            accession_number="0000320193-24-000123",
            cik="0000320193",
            ticker="AAPL",
            form_type="10-K",
            chunk_index=0,
            content="text",
        ).section
        == "filing_body"
    )


def test_agent_pipeline_tools_handle_missing_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TOOL_API_BASE_URL", raising=False)
    tools = build_tools()
    assert search_sec_filings in tools
    assert list_ingested_filings in tools
    assert get_financial_facts in tools

    res = search_sec_filings("gross margin", ticker="AAPL")
    assert res["configured"] is False
    assert "TOOL_API_BASE_URL" in res["error"]
