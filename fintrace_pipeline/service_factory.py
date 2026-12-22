"""Factory helpers wiring real GCP/Cloud SQL clients from `PipelineSettings`."""

from __future__ import annotations

from fintrace_pipeline.bq_store import BigQueryStore
from fintrace_pipeline.config import PipelineSettings
from fintrace_pipeline.embeddings import DeterministicHashEmbedder, Embedder, VertexAIEmbedder
from fintrace_pipeline.ingest import IngestionPipeline
from fintrace_pipeline.pg_store import PgVectorStore
from fintrace_pipeline.sec_edgar import SecEdgarClient
from fintrace_pipeline.storage import GcsStorageService


def build_embedder(settings: PipelineSettings) -> Embedder:
    """Return Vertex AI embedder (or zero-cost deterministic fallback if disabled)."""
    if not settings.embeddings_enabled:
        return DeterministicHashEmbedder(dim=settings.embedding_dim)
    return VertexAIEmbedder(
        project_id=settings.gcp_project,
        location=settings.gcp_location,
        model=settings.embedding_model,
        output_dimensionality=settings.embedding_dim,
    )


def build_pg_store(settings: PipelineSettings) -> PgVectorStore:
    """Create a `PgVectorStore` targeting Cloud SQL Unix socket or TCP DSN."""
    return PgVectorStore(dsn=settings.build_pg_dsn())


def build_bq_store(settings: PipelineSettings) -> BigQueryStore:
    """Create a `BigQueryStore` targeting the configured project and dataset."""
    if not settings.gcp_project:
        raise ValueError("GOOGLE_CLOUD_PROJECT must be set to initialize BigQueryStore.")
    return BigQueryStore(
        project_id=settings.gcp_project,
        dataset=settings.bq_dataset,
        location=settings.bq_location,
    )


def build_storage_service(settings: PipelineSettings) -> GcsStorageService:
    """Create a `GcsStorageService` targeting the configured raw filings bucket."""
    settings.validate_cloud_targets()
    assert settings.gcs_raw_bucket is not None
    return GcsStorageService(bucket_name=settings.gcs_raw_bucket)


def build_ingestion_pipeline(settings: PipelineSettings) -> IngestionPipeline:
    """Build the full `IngestionPipeline` wired to SEC EDGAR, GCS, PG, and BigQuery."""
    return IngestionPipeline(
        settings=settings,
        sec_client=SecEdgarClient(
            user_agent=settings.sec_user_agent,
            min_request_interval_sec=settings.sec_min_request_interval_sec,
        ),
        storage=build_storage_service(settings),
        embedder=build_embedder(settings),
        pg_store=build_pg_store(settings),
        bq_store=build_bq_store(settings),
    )
