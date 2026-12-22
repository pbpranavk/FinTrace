"""Minimal Google Cloud Storage wrapper for raw SEC filings and XBRL JSON."""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)


def parse_gcs_uri(uri: str) -> tuple[str, str]:
    """Split a `gs://bucket/object` URI into `(bucket, object_name)`."""
    if not uri.startswith("gs://"):
        raise ValueError(f"Invalid GCS URI (expected gs://...): {uri}")
    remainder = uri[5:]
    bucket, sep, object_name = remainder.partition("/")
    if not sep or not bucket or not object_name:
        raise ValueError(f"Invalid GCS URI (missing bucket or object path): {uri}")
    return bucket, object_name


def filing_object_name(ticker: str, form_type: str, accession_number: str, ext: str = "htm") -> str:
    """Return a deterministic object key for raw SEC filing documents."""
    safe_form = form_type.upper().replace("/", "-")
    safe_ext = ext.lstrip(".") or "txt"
    return f"raw/{ticker.upper()}/{safe_form}/{accession_number}.{safe_ext}"


def company_facts_object_name(cik: str) -> str:
    """Return a deterministic object key for SEC `companyfacts` JSON snapshots."""
    return f"companyfacts/CIK{cik.zfill(10)}.json"


class GcsStorageService:
    """Uploads and downloads raw SEC artifacts in a Cloud Storage bucket."""

    def __init__(self, *, bucket_name: str, client: Any | None = None) -> None:
        self.bucket_name = bucket_name
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            from google.cloud import storage

            self._client = storage.Client()
        return self._client

    def upload_text(
        self,
        object_name: str,
        content: str,
        *,
        content_type: str = "text/plain; charset=utf-8",
    ) -> str:
        """Upload UTF-8 text to GCS and return its `gs://` URI."""
        bucket = self._get_client().bucket(self.bucket_name)
        blob = bucket.blob(object_name)
        blob.upload_from_string(content, content_type=content_type)
        uri = f"gs://{self.bucket_name}/{object_name}"
        logger.info("Uploaded %d chars to %s", len(content), uri)
        return uri

    def upload_json(self, object_name: str, payload: dict[str, Any]) -> str:
        """Upload JSON payload to GCS and return its `gs://` URI."""
        encoded = json.dumps(payload, separators=(",", ":"))
        return self.upload_text(
            object_name,
            encoded,
            content_type="application/json; charset=utf-8",
        )

    def download_text(self, object_name_or_uri: str) -> str:
        """Download UTF-8 text from an object path or `gs://` URI."""
        if object_name_or_uri.startswith("gs://"):
            bucket_name, object_name = parse_gcs_uri(object_name_or_uri)
        else:
            bucket_name, object_name = self.bucket_name, object_name_or_uri
        blob = self._get_client().bucket(bucket_name).blob(object_name)
        return str(blob.download_as_text(encoding="utf-8"))
