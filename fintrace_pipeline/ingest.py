"""End-to-end SEC filing ingestion pipeline and Pub/Sub envelope parser."""

from __future__ import annotations

import base64
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fintrace_pipeline.chunking import chunk_filing_text
from fintrace_pipeline.config import PipelineSettings
from fintrace_pipeline.embeddings import Embedder
from fintrace_pipeline.models import FilingMetadata, IngestionRequest, IngestionResult
from fintrace_pipeline.sec_edgar import (
    SecEdgarClient,
    extract_company_metadata,
    select_filings_from_submissions,
)
from fintrace_pipeline.storage import (
    GcsStorageService,
    company_facts_object_name,
    filing_object_name,
)
from fintrace_pipeline.xbrl import normalize_company_facts

logger = logging.getLogger(__name__)


def _parse_raw_object_path(object_name: str) -> tuple[str | None, str | None, str | None]:
    """Parse `raw/<TICKER>/<FORM>/<ACCESSION>.<ext>` GCS paths from notifications."""
    parts = [p for p in object_name.split("/") if p]
    if len(parts) == 4 and parts[0] == "raw":
        ticker = parts[1].upper()
        form_type = parts[2].upper()
        accession = Path(parts[3]).stem
        return ticker, form_type, accession
    return None, None, None


def parse_pubsub_push_envelope(envelope: dict[str, Any]) -> IngestionRequest:
    """Decode a Pub/Sub push JSON envelope into an `IngestionRequest`.

    Supports both:
    1. Direct JSON trigger payloads: `{"ticker": "AAPL", "form_types": ["10-K"], "limit": 1}`
    2. GCS `OBJECT_FINALIZE` notification payloads matching `raw/<TICKER>/<FORM>/<ACCN>.htm`
    """
    message = envelope.get("message")
    if not isinstance(message, dict):
        raise ValueError("Invalid Pub/Sub envelope: missing 'message' object.")

    raw_data = message.get("data")
    attributes = message.get("attributes") or {}
    if not isinstance(raw_data, str) or not raw_data.strip():
        raise ValueError("Invalid Pub/Sub envelope: missing base64 'message.data'.")

    try:
        decoded_bytes = base64.b64decode(raw_data, validate=True)
        payload = json.loads(decoded_bytes.decode("utf-8"))
    except Exception as exc:
        raise ValueError(f"Failed to decode Pub/Sub message data as JSON: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError("Decoded Pub/Sub payload must be a JSON object.")

    # Detect GCS OBJECT_FINALIZE notification format.
    if "bucket" in payload and "name" in payload:
        bucket = str(payload["bucket"])
        object_name = str(payload["name"])
        event_type = str(attributes.get("eventType") or "")
        if event_type and event_type != "OBJECT_FINALIZE":
            raise ValueError(f"Ignoring unsupported GCS eventType: {event_type}")
        ticker, form_type, accession = _parse_raw_object_path(object_name)
        if not ticker or not accession:
            raise ValueError(
                f"GCS object '{object_name}' does not match raw/<TICKER>/<FORM>/<ACCESSION>.ext"
            )
        return IngestionRequest(
            ticker=ticker,
            form_types=(form_type,) if form_type else ("10-K", "10-Q"),
            limit=1,
            accession_number=accession,
            gcs_raw_uri=f"gs://{bucket}/{object_name}",
        )

    return IngestionRequest.model_validate(payload)


class IngestionPipeline:
    """Coordinates SEC EDGAR -> GCS -> chunk/embed -> Cloud SQL (pgvector) -> BigQuery."""

    def __init__(
        self,
        *,
        settings: PipelineSettings,
        sec_client: SecEdgarClient,
        storage: GcsStorageService,
        embedder: Embedder,
        pg_store: Any,
        bq_store: Any,
    ) -> None:
        self.settings = settings
        self.sec_client = sec_client
        self.storage = storage
        self.embedder = embedder
        self.pg_store = pg_store
        self.bq_store = bq_store

    def run(self, request: IngestionRequest) -> IngestionResult:
        """Execute an idempotent ingestion run for a single company request."""
        if not request.ticker and not request.cik:
            raise ValueError("Either 'ticker' or 'cik' must be provided.")

        if request.ticker:
            ticker = request.ticker.strip().upper()
            if self.settings.allowed_tickers and ticker not in self.settings.allowed_tickers:
                raise ValueError(f"Ticker '{ticker}' is not in ALLOWED_TICKERS.")
            cik = request.cik.zfill(10) if request.cik else self.sec_client.resolve_cik(ticker)
        else:
            cik = str(request.cik).zfill(10)
            ticker = cik

        submissions = self.sec_client.fetch_submissions(cik)
        now = datetime.now(tz=UTC)
        company = extract_company_metadata(submissions, cik=cik, ticker=ticker, updated_at=now)
        ticker = company.ticker

        filings = select_filings_from_submissions(
            submissions,
            cik=cik,
            ticker=ticker,
            form_types=request.form_types,
            limit=request.limit,
            accession_number=request.accession_number,
        )

        result = IngestionResult(ticker=ticker, cik=cik)
        if not filings:
            logger.info("No matching SEC filings found for %s (%s)", ticker, request.form_types)
            return result

        # Upsert company metadata once per run.
        self.bq_store.upsert_company(company)

        ingested_filings: list[FilingMetadata] = []
        ingested_accessions: set[str] = set()

        for filing in filings:
            if not request.force and self.pg_store.filing_exists(filing.accession_number):
                result.filings_skipped += 1
                result.details.append(
                    {"accession_number": filing.accession_number, "status": "skipped_existing"}
                )
                continue

            if request.gcs_raw_uri:
                raw_text = self.storage.download_text(request.gcs_raw_uri)
                gcs_uri = request.gcs_raw_uri
            else:
                if not filing.source_url:
                    raise ValueError(f"Filing {filing.accession_number} has no source URL.")
                raw_text = self.sec_client.fetch_filing_text(filing.source_url)
                ext = Path(filing.primary_document or "filing.htm").suffix or ".htm"
                object_name = filing_object_name(
                    filing.ticker, filing.form_type, filing.accession_number, ext=ext
                )
                content_type = (
                    "text/html; charset=utf-8"
                    if ext.lower() in {".htm", ".html"}
                    else "text/plain; charset=utf-8"
                )
                gcs_uri = self.storage.upload_text(
                    object_name, raw_text, content_type=content_type
                )

            enriched = filing.model_copy(update={"gcs_raw_uri": gcs_uri, "ingested_at": now})
            chunks = chunk_filing_text(
                enriched,
                raw_text,
                chunk_size=self.settings.chunk_size,
                chunk_overlap=self.settings.chunk_overlap,
                max_chunks=self.settings.max_chunks_per_filing,
            )
            embeddings = self.embedder.embed_texts(
                [c.content for c in chunks],
                task_type="RETRIEVAL_DOCUMENT",
            )
            indexed = self.pg_store.upsert_filing_and_chunks(
                enriched.model_copy(update={"chunk_count": len(chunks)}),
                chunks,
                embeddings,
            )
            ingested_filings.append(enriched.model_copy(update={"chunk_count": indexed}))
            ingested_accessions.add(enriched.accession_number)

            result.filings_processed += 1
            result.chunks_indexed += indexed
            result.gcs_uris.append(gcs_uri)
            result.accession_numbers.append(enriched.accession_number)
            result.details.append(
                {
                    "accession_number": enriched.accession_number,
                    "form_type": enriched.form_type,
                    "chunks_indexed": indexed,
                    "gcs_raw_uri": gcs_uri,
                    "status": "indexed",
                }
            )

        if ingested_filings:
            self.bq_store.upsert_filings(ingested_filings)
            company_facts = self.sec_client.fetch_company_facts(cik)
            facts_uri = self.storage.upload_json(company_facts_object_name(cik), company_facts)
            result.gcs_uris.append(facts_uri)

            normalized_facts = normalize_company_facts(
                company_facts,
                ticker=ticker,
                cik=cik,
                accession_numbers=ingested_accessions,
                form_types=request.form_types,
                min_fiscal_year=self.settings.min_fiscal_year,
                ingested_at=now,
            )
            result.facts_loaded = self.bq_store.upsert_financial_facts(normalized_facts)

        return result
