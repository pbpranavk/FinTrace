# US2 — Data & Backend Pipeline (Low-Cost Demo Architecture)

Minimal, production-shaped SEC filing ingestion pipeline and read-only tool API designed to stay **as close to \$0/month as possible** on Google Cloud.

## Architecture

```mermaid
flowchart LR
    SEC["SEC EDGAR (Free Public API)"] --> W["Cloud Run: fintrace-ingestion-worker<br/>(min=0, max=1, 512Mi)"]
    PUB["Pub/Sub: fintrace-sec-ingestion"] -->|OIDC push| W
    GCS["Cloud Storage: raw/ & companyfacts/<br/>(30d auto-delete)"] -->|OBJECT_FINALIZE| PUB
    W -->|raw HTML & XBRL JSON| GCS
    W -->|chunks + 768d embeddings| PG["Cloud SQL PostgreSQL (pgvector)<br/>or local Docker pgvector ($0)"]
    W -->|FREE batch load jobs| BQ["BigQuery: fintrace_sec<br/>(companies, filings, financial_facts)"]
    API["Cloud Run: fintrace-tool-api<br/>(strictly read-only, min=0, max=1)"] --> PG
    API --> BQ
    AGENT["ADK Agent (pipeline_tools.py)"] -->|GET /v1/*| API
```

## Cost Breakdown (Demo Usage)

| Component | Configuration | Free Tier | Est. Demo Cost |
| --- | --- | --- | --- |
| SEC EDGAR API | Public `data.sec.gov` JSON | Unlimited (rate-limited) | **\$0.00** |
| Cloud Storage | Standard, `us-central1`, 30-day delete | 5 GB-mo | **\$0.00** |
| Pub/Sub | 1 topic + 1 push subscription | 10 GB/mo | **\$0.00** |
| Cloud Run (2 services, 1 image) | `min-instances=0`, `max-instances=1`, 512 Mi | 2M req/mo, 360k GB-s | **\$0.00** |
| Artifact Registry | Single slim image (`Dockerfile.pipeline`) | 500 MB/mo | **\$0.00** |
| BigQuery | Batch load jobs (no streaming inserts) | 10 GB store, 1 TB query/mo | **\$0.00** |
| Vertex AI Embeddings | `text-embedding-005`, capped at 100 chunks/filing | Pay-per-token | **<\$0.01 / filing** |
| Cloud SQL (`pgvector`) | Optional `db-f1-micro`, zonal, 10 GB `pd-hdd`, no backup | *No permanent free tier* | **\$0** local Docker / **~\$0.01/hr** running / **~\$0.40/mo** stopped |

> [!TIP]
> **Cloud SQL is the only component without a permanent free tier.**
> Keep `ENABLE_CLOUD_SQL=false` (the default) and use `docker compose --profile data up -d postgres` for \$0 local demos, or run `./scripts/manage_us2_cost.sh stop-db` immediately after a cloud demo.

## 1. Local \$0 Setup & Schema Init

```bash
docker compose --profile data up -d postgres
pip install -e ".[pipeline,dev]"
```

The compose volume automatically initializes [pgvector_schema.sql](file:///Users/pranav/learning/FinTrace/sql/pgvector_schema.sql).

## 2. Bootstrap GCP (Free-Tier Only by Default)

```bash
GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 ./scripts/setup_us2_gcp.sh
```

To also provision the smallest Cloud SQL instance (`db-f1-micro`, `pd-hdd`):

```bash
GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 \
  ENABLE_CLOUD_SQL=true \
  PG_PASSWORD='strong-demo-password' \
  ./scripts/setup_us2_gcp.sh
```

Then apply `sql/pgvector_schema.sql` once via `gcloud sql connect` or Cloud SQL Auth Proxy.

## 3. Deploy Cloud Run Worker + Read-Only Tool API

```bash
GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 \
  CLOUD_SQL_INSTANCE_CONNECTION_NAME=first-gcp-project-348710:us-central1:fintrace-pg-demo \
  ./scripts/deploy_us2_cloud_run.sh
```

## 4. Trigger Demo Ingestion & Query

```bash
# Publish a single 10-K ingestion job (AAPL)
GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 \
  ./scripts/manage_us2_cost.sh trigger AAPL 10-K

# Read-only Tool API endpoints (zero write routes):
#   GET /healthz
#   GET /v1/filings?ticker=AAPL&form_type=10-K&limit=20
#   GET /v1/search?q=gross+margin+services+revenue&ticker=AAPL&limit=8
#   GET /v1/financials?ticker=AAPL&metric=revenue&fiscal_year=2024
#   GET /v1/financials/metrics
```

## 5. Pause or Clean Up After Demo

```bash
GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 ./scripts/manage_us2_cost.sh stop-db
# Or delete everything:
GOOGLE_CLOUD_PROJECT=first-gcp-project-348710 ./scripts/manage_us2_cost.sh teardown
```
