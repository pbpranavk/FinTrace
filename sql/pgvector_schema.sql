-- Minimal Cloud SQL PostgreSQL + pgvector schema for FinTrace US2 demo.
-- Sized for db-f1-micro (614 MB RAM): exact cosine search is instant for
-- small demo corpora (<5k chunks). Enable the optional HNSW index below once
-- the corpus grows beyond a few thousand chunks.

CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS filings (
    accession_number TEXT PRIMARY KEY,
    cik              TEXT NOT NULL,
    ticker           TEXT NOT NULL,
    form_type        TEXT NOT NULL,
    filing_date      DATE,
    report_date      DATE,
    primary_document TEXT,
    source_url       TEXT,
    gcs_raw_uri      TEXT,
    chunk_count      INTEGER NOT NULL DEFAULT 0,
    ingested_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_filings_ticker_form_date
    ON filings (ticker, form_type, filing_date DESC);

CREATE TABLE IF NOT EXISTS filing_chunks (
    chunk_id         TEXT PRIMARY KEY,
    accession_number TEXT NOT NULL REFERENCES filings(accession_number) ON DELETE CASCADE,
    cik              TEXT NOT NULL,
    ticker           TEXT NOT NULL,
    form_type        TEXT NOT NULL,
    filing_date      DATE,
    section          TEXT NOT NULL DEFAULT 'filing_body',
    chunk_index      INTEGER NOT NULL,
    content          TEXT NOT NULL,
    content_tsv      TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', content)) STORED,
    embedding        vector(768) NOT NULL,
    source_url       TEXT,
    gcs_raw_uri      TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_filing_chunks_accession
    ON filing_chunks (accession_number);

CREATE INDEX IF NOT EXISTS idx_filing_chunks_ticker_form
    ON filing_chunks (ticker, form_type);

CREATE INDEX IF NOT EXISTS idx_filing_chunks_tsv
    ON filing_chunks USING GIN (content_tsv);

-- Optional ANN index for larger datasets (skip on tiny demo sets to save RAM):
-- CREATE INDEX IF NOT EXISTS idx_filing_chunks_embedding_hnsw
--     ON filing_chunks USING hnsw (embedding vector_cosine_ops)
--     WITH (m = 16, ef_construction = 64);
