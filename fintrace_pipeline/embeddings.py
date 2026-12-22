"""Pluggable embedding service backed by Vertex AI (via `google-genai`)."""

from __future__ import annotations

import hashlib
import logging
import math
from collections.abc import Sequence
from typing import Any, Protocol

logger = logging.getLogger(__name__)


class Embedder(Protocol):
    """Protocol implemented by Vertex AI and test/local embedding providers."""

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
    ) -> list[list[float]]:
        """Return one embedding vector per input text."""


class VertexAIEmbedder:
    """Calls Vertex AI text embeddings in small batches using Application Default Credentials."""

    def __init__(
        self,
        *,
        project_id: str | None,
        location: str = "us-central1",
        model: str = "text-embedding-005",
        output_dimensionality: int = 768,
        batch_size: int = 32,
        client: Any | None = None,
    ) -> None:
        self.project_id = project_id
        self.location = location
        self.model = model
        self.output_dimensionality = output_dimensionality
        self.batch_size = batch_size
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            from google import genai

            self._client = genai.Client(
                vertexai=True,
                project=self.project_id,
                location=self.location,
            )
        return self._client

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
    ) -> list[list[float]]:
        if not texts:
            return []

        from google.genai import types

        client = self._get_client()
        vectors: list[list[float]] = []

        for start in range(0, len(texts), self.batch_size):
            batch = list(texts[start : start + self.batch_size])
            response = client.models.embed_content(
                model=self.model,
                contents=batch,
                config=types.EmbedContentConfig(
                    task_type=task_type,
                    output_dimensionality=self.output_dimensionality,
                ),
            )
            for item in response.embeddings:
                vectors.append([float(v) for v in item.values])

        return vectors


class DeterministicHashEmbedder:
    """Zero-cost local fallback embedder for offline demos and unit tests.

    NOT suitable for semantic quality benchmarks — use `VertexAIEmbedder` in cloud demos.
    """

    def __init__(self, dim: int = 768) -> None:
        self.dim = dim

    def embed_texts(
        self,
        texts: Sequence[str],
        *,
        task_type: str = "RETRIEVAL_DOCUMENT",
    ) -> list[list[float]]:
        del task_type
        vectors: list[list[float]] = []
        for text in texts:
            vec = [0.0] * self.dim
            tokens = text.lower().split()
            if not tokens:
                vectors.append(vec)
                continue
            for token in tokens:
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                idx = int.from_bytes(digest[:4], "big") % self.dim
                sign = 1.0 if digest[4] % 2 == 0 else -1.0
                vec[idx] += sign
            norm = math.sqrt(sum(v * v for v in vec)) or 1.0
            vectors.append([v / norm for v in vec])
        return vectors
