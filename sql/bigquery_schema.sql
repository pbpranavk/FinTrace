-- Minimal normalized BigQuery schema for FinTrace US2 demo.
-- Replace `${PROJECT_ID}` and `${DATASET}` (or run via scripts/setup_us2_gcp.sh).
-- Uses permanent BigQuery free tier: 10 GB storage, 1 TB queries/month.
-- Load via batch load jobs (FREE) instead of streaming inserts.

CREATE SCHEMA IF NOT EXISTS `${PROJECT_ID}.${DATASET}`
OPTIONS (
  location = "${LOCATION}",
  description = "FinTrace US2 normalized SEC filings and XBRL financial facts"
);

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.companies` (
  cik        STRING NOT NULL,
  ticker     STRING NOT NULL,
  name       STRING,
  sic        STRING,
  updated_at TIMESTAMP NOT NULL
)
CLUSTER BY ticker;

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.filings` (
  accession_number STRING NOT NULL,
  cik              STRING NOT NULL,
  ticker           STRING NOT NULL,
  form_type        STRING NOT NULL,
  filing_date      DATE,
  report_date      DATE,
  primary_document STRING,
  source_url       STRING,
  gcs_raw_uri      STRING,
  ingested_at      TIMESTAMP NOT NULL
)
PARTITION BY filing_date
CLUSTER BY ticker, form_type;

CREATE TABLE IF NOT EXISTS `${PROJECT_ID}.${DATASET}.financial_facts` (
  fact_id          STRING NOT NULL,
  accession_number STRING NOT NULL,
  cik              STRING NOT NULL,
  ticker           STRING NOT NULL,
  form_type        STRING,
  taxonomy         STRING NOT NULL,
  tag              STRING NOT NULL,
  metric_name      STRING NOT NULL,
  value            FLOAT64 NOT NULL,
  unit             STRING NOT NULL,
  fiscal_year      INT64,
  fiscal_period    STRING,
  period_start     DATE,
  period_end       DATE,
  filed_date       DATE,
  frame            STRING,
  ingested_at      TIMESTAMP NOT NULL
)
PARTITION BY filed_date
CLUSTER BY ticker, metric_name, fiscal_year;
