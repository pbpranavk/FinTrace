"""Cloud Run ingestion worker service (`fintrace-ingestion-worker`).

Deploy with `--no-allow-unauthenticated` and invoke via Pub/Sub push OIDC token.
"""

# Keep annotations eager: FastAPI must resolve the factory-local Request type.

import logging
import secrets
from typing import Any

from fintrace_pipeline.config import PipelineSettings, get_pipeline_settings
from fintrace_pipeline.ingest import IngestionPipeline, parse_pubsub_push_envelope
from fintrace_pipeline.models import IngestionRequest, IngestionResult
from fintrace_pipeline.service_factory import build_ingestion_pipeline

logger = logging.getLogger(__name__)


class IngestionWorkerService:
    """Framework-agnostic handler logic for Pub/Sub and manual demo ingestion."""

    def __init__(self, *, settings: PipelineSettings, pipeline: IngestionPipeline) -> None:
        self.settings = settings
        self.pipeline = pipeline

    def health(self) -> dict[str, Any]:
        return {
            "status": "ok",
            "service": "fintrace-ingestion-worker",
            "embeddings_enabled": self.settings.embeddings_enabled,
            "bq_dataset": self.settings.bq_dataset,
            "gcs_bucket_configured": bool(self.settings.gcs_raw_bucket),
        }

    def handle_pubsub_envelope(self, envelope: dict[str, Any]) -> IngestionResult:
        request = parse_pubsub_push_envelope(envelope)
        return self.pipeline.run(request)

    def handle_manual_ingest(self, request: IngestionRequest) -> IngestionResult:
        return self.pipeline.run(request)


def _check_optional_api_key(expected: str | None, provided: str | None) -> bool:
    if not expected:
        return True
    if not provided:
        return False
    return secrets.compare_digest(expected, provided)


def create_worker_app(
    settings: PipelineSettings | None = None,
    *,
    pipeline: IngestionPipeline | None = None,
) -> Any:
    """Create the FastAPI app for Cloud Run ingestion workers (`--factory`)."""
    from fastapi import FastAPI, Header, HTTPException, Request

    resolved = settings or get_pipeline_settings()
    logging.basicConfig(level=resolved.log_level)
    resolved_pipeline = pipeline or build_ingestion_pipeline(resolved)
    worker = IngestionWorkerService(settings=resolved, pipeline=resolved_pipeline)

    app = FastAPI(
        title="FinTrace Ingestion Worker",
        version="0.1.0",
        description="Receives Pub/Sub SEC ingestion events, indexes pgvector, and loads BigQuery.",
    )

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return worker.health()

    @app.post("/pubsub/ingest")
    async def pubsub_ingest(request: Request) -> dict[str, Any]:
        try:
            envelope = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON body: {exc}") from exc

        if not isinstance(envelope, dict):
            raise HTTPException(status_code=400, detail="Pub/Sub envelope must be a JSON object.")

        try:
            result = worker.handle_pubsub_envelope(envelope)
        except ValueError as exc:
            # Return 400 on permanent payload/validation errors so Pub/Sub does not spin forever.
            logger.warning("Rejected Pub/Sub ingestion message: %s", exc)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Ingestion worker failed for Pub/Sub message.")
            raise HTTPException(status_code=500, detail="Ingestion failed.") from exc

        return result.model_dump(mode="json")

    @app.post("/ingest")
    def manual_ingest(
        payload: IngestionRequest,
        x_api_key: str | None = Header(default=None),
    ) -> dict[str, Any]:
        if not _check_optional_api_key(resolved.tool_api_key, x_api_key):
            raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key.")
        try:
            result = worker.handle_manual_ingest(payload)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            logger.exception("Manual ingestion failed.")
            raise HTTPException(status_code=500, detail="Ingestion failed.") from exc

        return result.model_dump(mode="json")

    return app
