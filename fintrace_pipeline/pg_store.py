"""Cloud SQL PostgreSQL + pgvector store with hybrid RRF search."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from fintrace_pipeline.models import FilingChunk, FilingMetadata, SearchResultItem

logger = logging.getLogger(__name__)

DEFAULT_SCHEMA_PATH = Path(__file__).resolve().parent.parent / "sql" / "pgvector_schema.sql"


def format_pgvector(vector: Sequence[float]) -> str:
    """Format a float sequence as a PostgreSQL `vector` literal."""
    return "[" + ",".join(f"{float(v):.8f}" for v in vector) + "]"


def build_hybrid_rrf_query(
    *,
    has_ticker: bool,
    has_form_type: bool,
    candidate_limit: int = 40,
) -> str:
    """Build parameterized SQL performing Reciprocal Rank Fusion over pgvector + FTS."""
    filters: list[str] = []
    if has_ticker:
        filters.append("ticker = %(ticker)s")
    if has_form_type:
        filters.append("form_type = %(form_type)s")
    where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
    fts_and = f"AND {' AND '.join(filters)}" if filters else ""

    return f"""
WITH vector_ranked AS (
    SELECT
        chunk_id,
        ROW_NUMBER() OVER (ORDER BY embedding <=> %(embedding)s::vector ASC) AS vector_rank
    FROM filing_chunks
    {where_clause}
    ORDER BY embedding <=> %(embedding)s::vector ASC
    LIMIT {int(candidate_limit)}
),
fts_ranked AS (
    SELECT
        chunk_id,
        ROW_NUMBER() OVER (
            ORDER BY ts_rank_cd(content_tsv, websearch_to_tsquery('english', %(query)s)) DESC
        ) AS fts_rank
    FROM filing_chunks
    WHERE content_tsv @@ websearch_to_tsquery('english', %(query)s)
    {fts_and}
    ORDER BY ts_rank_cd(content_tsv, websearch_to_tsquery('english', %(query)s)) DESC
    LIMIT {int(candidate_limit)}
),
fused AS (
    SELECT
        COALESCE(v.chunk_id, f.chunk_id) AS chunk_id,
        v.vector_rank,
        f.fts_rank,
        (
            COALESCE(1.0 / (%(rrf_k)s + v.vector_rank), 0.0)
            + COALESCE(1.0 / (%(rrf_k)s + f.fts_rank), 0.0)
        ) AS rrf_score
    FROM vector_ranked v
    FULL OUTER JOIN fts_ranked f ON v.chunk_id = f.chunk_id
)
SELECT
    c.chunk_id,
    c.accession_number,
    c.ticker,
    c.form_type,
    c.filing_date,
    c.section,
    c.chunk_index,
    c.content,
    c.source_url,
    c.gcs_raw_uri,
    fused.vector_rank,
    fused.fts_rank,
    fused.rrf_score
FROM fused
JOIN filing_chunks c ON c.chunk_id = fused.chunk_id
ORDER BY fused.rrf_score DESC, c.filing_date DESC NULLS LAST, c.chunk_index ASC
LIMIT %(limit)s;
"""  # noqa: S608 — only static filter clauses and validated int literal are interpolated.


class PgVectorStore:
    """Manages filing chunks and hybrid search in Cloud SQL PostgreSQL (pgvector)."""

    def __init__(self, *, dsn: str, connect_fn: Any | None = None) -> None:
        self.dsn = dsn
        self._connect_fn = connect_fn

    def _connect(self) -> Any:
        if self._connect_fn is not None:
            return self._connect_fn(self.dsn)
        import psycopg

        return psycopg.connect(self.dsn)

    def ensure_schema(self, schema_path: Path = DEFAULT_SCHEMA_PATH) -> None:
        """Apply the idempotent pgvector DDL schema."""
        sql = schema_path.read_text(encoding="utf-8")
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql)
            conn.commit()

    def filing_exists(self, accession_number: str) -> bool:
        """Return True if the filing accession number is already indexed."""
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT 1 FROM filings WHERE accession_number = %s LIMIT 1",
                (accession_number,),
            )
            return cur.fetchone() is not None

    def upsert_filing_and_chunks(
        self,
        filing: FilingMetadata,
        chunks: Sequence[FilingChunk],
        embeddings: Sequence[Sequence[float]],
    ) -> int:
        """Idempotently replace a filing and its indexed chunks in one transaction."""
        if len(chunks) != len(embeddings):
            raise ValueError(
                f"Chunk count ({len(chunks)}) does not match embedding count ({len(embeddings)})."
            )

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO filings (
                    accession_number, cik, ticker, form_type, filing_date, report_date,
                    primary_document, source_url, gcs_raw_uri, chunk_count, ingested_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, COALESCE(%s, NOW()))
                ON CONFLICT (accession_number) DO UPDATE SET
                    cik = EXCLUDED.cik,
                    ticker = EXCLUDED.ticker,
                    form_type = EXCLUDED.form_type,
                    filing_date = EXCLUDED.filing_date,
                    report_date = EXCLUDED.report_date,
                    primary_document = EXCLUDED.primary_document,
                    source_url = EXCLUDED.source_url,
                    gcs_raw_uri = EXCLUDED.gcs_raw_uri,
                    chunk_count = EXCLUDED.chunk_count,
                    ingested_at = EXCLUDED.ingested_at
                """,
                (
                    filing.accession_number,
                    filing.cik,
                    filing.ticker,
                    filing.form_type,
                    filing.filing_date,
                    filing.report_date,
                    filing.primary_document,
                    filing.source_url,
                    filing.gcs_raw_uri,
                    len(chunks),
                    filing.ingested_at,
                ),
            )
            cur.execute(
                "DELETE FROM filing_chunks WHERE accession_number = %s",
                (filing.accession_number,),
            )
            for chunk, vector in zip(chunks, embeddings, strict=True):
                cur.execute(
                    """
                    INSERT INTO filing_chunks (
                        chunk_id, accession_number, cik, ticker, form_type, filing_date,
                        section, chunk_index, content, embedding, source_url, gcs_raw_uri
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s)
                    """,
                    (
                        chunk.chunk_id,
                        chunk.accession_number,
                        chunk.cik,
                        chunk.ticker,
                        chunk.form_type,
                        chunk.filing_date,
                        chunk.section,
                        chunk.chunk_index,
                        chunk.content,
                        format_pgvector(vector),
                        chunk.source_url,
                        chunk.gcs_raw_uri,
                    ),
                )
            conn.commit()

        logger.info("Indexed %d chunks for %s (%s)", len(chunks), filing.ticker, filing.form_type)
        return len(chunks)

    def list_filings(
        self,
        *,
        ticker: str | None = None,
        form_type: str | None = None,
        limit: int = 20,
    ) -> list[FilingMetadata]:
        """Read-only query listing ingested filings ordered newest first."""
        filters: list[str] = []
        params: list[Any] = []
        if ticker:
            filters.append("ticker = %s")
            params.append(ticker.upper())
        if form_type:
            filters.append("form_type = %s")
            params.append(form_type.upper())
        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
        params.append(max(1, min(limit, 100)))

        sql = f"""
            SELECT accession_number, cik, ticker, form_type, filing_date, report_date,
                   primary_document, source_url, gcs_raw_uri, chunk_count, ingested_at
            FROM filings
            {where_clause}
            ORDER BY filing_date DESC NULLS LAST, ingested_at DESC
            LIMIT %s
        """  # noqa: S608 — parameterized values with static filter clauses only.

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, tuple(params))
            rows = cur.fetchall()

        return [
            FilingMetadata(
                accession_number=row[0],
                cik=row[1],
                ticker=row[2],
                form_type=row[3],
                filing_date=row[4],
                report_date=row[5],
                primary_document=row[6],
                source_url=row[7],
                gcs_raw_uri=row[8],
                chunk_count=int(row[9]),
                ingested_at=row[10],
            )
            for row in rows
        ]

    def hybrid_search(
        self,
        *,
        query: str,
        query_embedding: Sequence[float],
        ticker: str | None = None,
        form_type: str | None = None,
        limit: int = 8,
        rrf_k: int = 60,
    ) -> list[SearchResultItem]:
        """Execute read-only hybrid search combining pgvector cosine + FTS with RRF."""
        bounded_limit = max(1, min(limit, 25))
        candidate_limit = max(25, bounded_limit * 4)
        sql = build_hybrid_rrf_query(
            has_ticker=bool(ticker),
            has_form_type=bool(form_type),
            candidate_limit=candidate_limit,
        )
        params: dict[str, Any] = {
            "query": query,
            "embedding": format_pgvector(query_embedding),
            "rrf_k": float(rrf_k),
            "limit": bounded_limit,
        }
        if ticker:
            params["ticker"] = ticker.upper()
        if form_type:
            params["form_type"] = form_type.upper()

        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall()

        return [
            SearchResultItem(
                chunk_id=row[0],
                accession_number=row[1],
                ticker=row[2],
                form_type=row[3],
                filing_date=row[4],
                section=row[5],
                chunk_index=int(row[6]),
                content=row[7],
                source_url=row[8],
                gcs_raw_uri=row[9],
                vector_rank=int(row[10]) if row[10] is not None else None,
                fts_rank=int(row[11]) if row[11] is not None else None,
                rrf_score=round(float(row[12]), 6),
            )
            for row in rows
        ]
