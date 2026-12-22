"""Configuration for the US2 SEC filing ingestion pipeline and read-only tool API."""

from __future__ import annotations

import os
from collections.abc import Mapping
from functools import lru_cache

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict


def _clean_optional(raw: str | None) -> str | None:
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped or None


def _parse_bool(raw: str | None, *, default: bool = False) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _parse_int(raw: str | None, *, default: int) -> int:
    if raw is None or raw.strip() == "":
        return default
    return int(raw.strip())


def _parse_csv(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(item.strip().upper() for item in raw.split(",") if item.strip())


class PipelineSettings(BaseModel):
    """Runtime settings for ingestion workers and the read-only tool API."""

    model_config = ConfigDict(frozen=True)

    log_level: str = "INFO"
    gcp_project: str | None = None
    gcp_location: str = "us-central1"

    # Cloud Storage & Pub/Sub
    gcs_raw_bucket: str | None = None
    pubsub_topic: str = "fintrace-sec-ingestion"

    # BigQuery (normalized tables)
    bq_dataset: str = "fintrace_sec"
    bq_location: str = "us-central1"

    # Cloud SQL / PostgreSQL + pgvector
    pg_dsn: str | None = None
    cloud_sql_instance_connection_name: str | None = None
    pg_database: str = "fintrace"
    pg_user: str = "fintrace"
    pg_password: str | None = None
    pg_host: str = "127.0.0.1"
    pg_port: int = 5432

    # SEC EDGAR (free public API; compliant User-Agent required)
    sec_user_agent: str = "FinTraceDemo/0.1 (demo@fintrace.local)"
    sec_min_request_interval_sec: float = 0.2

    # Chunking & Vertex AI embeddings (cost guardrails for demo)
    embedding_model: str = "text-embedding-005"
    embedding_dim: int = 768
    embeddings_enabled: bool = True
    chunk_size: int = 1200
    chunk_overlap: int = 150
    max_chunks_per_filing: int = 100
    min_fiscal_year: int = 2022

    # Optional lightweight demo auth for API endpoints
    tool_api_key: str | None = None
    allowed_tickers: tuple[str, ...] = ()

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> PipelineSettings:
        """Load pipeline settings from an environment mapping."""
        source = os.environ if env is None else env
        project = _clean_optional(source.get("GOOGLE_CLOUD_PROJECT"))
        location = _clean_optional(source.get("GOOGLE_CLOUD_LOCATION")) or "us-central1"
        default_bucket = f"{project}-fintrace-sec-raw" if project else None
        raw_interval = _clean_optional(source.get("SEC_MIN_REQUEST_INTERVAL_SEC"))

        return cls(
            log_level=(_clean_optional(source.get("LOG_LEVEL")) or "INFO").upper(),
            gcp_project=project,
            gcp_location=location,
            gcs_raw_bucket=_clean_optional(source.get("GCS_RAW_BUCKET")) or default_bucket,
            pubsub_topic=_clean_optional(source.get("PUBSUB_TOPIC")) or "fintrace-sec-ingestion",
            bq_dataset=_clean_optional(source.get("BQ_DATASET")) or "fintrace_sec",
            bq_location=_clean_optional(source.get("BQ_LOCATION")) or location,
            pg_dsn=_clean_optional(source.get("PG_DSN")),
            cloud_sql_instance_connection_name=_clean_optional(
                source.get("CLOUD_SQL_INSTANCE_CONNECTION_NAME")
            ),
            pg_database=_clean_optional(source.get("PG_DATABASE")) or "fintrace",
            pg_user=_clean_optional(source.get("PG_USER")) or "fintrace",
            pg_password=_clean_optional(source.get("PG_PASSWORD")),
            pg_host=_clean_optional(source.get("PG_HOST")) or "127.0.0.1",
            pg_port=_parse_int(source.get("PG_PORT"), default=5432),
            sec_user_agent=(
                _clean_optional(source.get("SEC_USER_AGENT"))
                or "FinTraceDemo/0.1 (demo@fintrace.local)"
            ),
            sec_min_request_interval_sec=float(raw_interval) if raw_interval else 0.2,
            embedding_model=(
                _clean_optional(source.get("EMBEDDING_MODEL")) or "text-embedding-005"
            ),
            embedding_dim=_parse_int(source.get("EMBEDDING_DIM"), default=768),
            embeddings_enabled=_parse_bool(source.get("EMBEDDINGS_ENABLED"), default=True),
            chunk_size=_parse_int(source.get("CHUNK_SIZE"), default=1200),
            chunk_overlap=_parse_int(source.get("CHUNK_OVERLAP"), default=150),
            max_chunks_per_filing=_parse_int(source.get("MAX_CHUNKS_PER_FILING"), default=100),
            min_fiscal_year=_parse_int(source.get("MIN_FISCAL_YEAR"), default=2022),
            tool_api_key=_clean_optional(source.get("TOOL_API_KEY")),
            allowed_tickers=_parse_csv(source.get("ALLOWED_TICKERS")),
        )

    def build_pg_dsn(self) -> str:
        """Return a PostgreSQL DSN for direct TCP or Cloud SQL Auth Proxy Unix socket."""
        if self.pg_dsn:
            return self.pg_dsn
        password_part = f" password={self.pg_password}" if self.pg_password else ""
        if self.cloud_sql_instance_connection_name:
            socket_dir = f"/cloudsql/{self.cloud_sql_instance_connection_name}"
            return (
                f"host={socket_dir} dbname={self.pg_database} "
                f"user={self.pg_user}{password_part}"
            )
        return (
            f"host={self.pg_host} port={self.pg_port} "
            f"dbname={self.pg_database} user={self.pg_user}{password_part}"
        )

    def validate_cloud_targets(self) -> None:
        """Ensure GCP project and GCS bucket are configured before cloud I/O."""
        if not self.gcp_project:
            raise ValueError("GOOGLE_CLOUD_PROJECT must be set for cloud pipeline operations.")
        if not self.gcs_raw_bucket:
            raise ValueError("GCS_RAW_BUCKET must be set (or derivable from GOOGLE_CLOUD_PROJECT).")


@lru_cache(maxsize=1)
def get_pipeline_settings() -> PipelineSettings:
    """Load `.env` (without overriding existing env vars) and return cached settings."""
    load_dotenv(override=False)
    return PipelineSettings.from_env()
