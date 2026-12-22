"""BigQuery store using FREE batch load jobs and parameterized read-only queries."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from fintrace_pipeline.models import CompanyMetadata, FilingMetadata, FinancialFact

logger = logging.getLogger(__name__)

DEFAULT_BQ_SCHEMA_PATH = Path(__file__).resolve().parent.parent / "sql" / "bigquery_schema.sql"


def _iso_or_none(val: date | datetime | None) -> str | None:
    if val is None:
        return None
    return val.isoformat()


def serialize_company(company: CompanyMetadata) -> dict[str, Any]:
    """Serialize `CompanyMetadata` for a BigQuery JSON batch load job."""
    return {
        "cik": company.cik,
        "ticker": company.ticker,
        "name": company.name,
        "sic": company.sic,
        "updated_at": company.updated_at.isoformat(),
    }


def serialize_filing(filing: FilingMetadata) -> dict[str, Any]:
    """Serialize `FilingMetadata` for a BigQuery JSON batch load job."""
    ingested_at = filing.ingested_at or datetime.now(tz=UTC)
    return {
        "accession_number": filing.accession_number,
        "cik": filing.cik,
        "ticker": filing.ticker,
        "form_type": filing.form_type,
        "filing_date": _iso_or_none(filing.filing_date),
        "report_date": _iso_or_none(filing.report_date),
        "primary_document": filing.primary_document,
        "source_url": filing.source_url,
        "gcs_raw_uri": filing.gcs_raw_uri,
        "ingested_at": ingested_at.isoformat(),
    }


def serialize_fact(fact: FinancialFact) -> dict[str, Any]:
    """Serialize `FinancialFact` for a BigQuery JSON batch load job."""
    return {
        "fact_id": fact.fact_id,
        "accession_number": fact.accession_number,
        "cik": fact.cik,
        "ticker": fact.ticker,
        "form_type": fact.form_type,
        "taxonomy": fact.taxonomy,
        "tag": fact.tag,
        "metric_name": fact.metric_name,
        "value": fact.value,
        "unit": fact.unit,
        "fiscal_year": fact.fiscal_year,
        "fiscal_period": fact.fiscal_period,
        "period_start": _iso_or_none(fact.period_start),
        "period_end": _iso_or_none(fact.period_end),
        "filed_date": _iso_or_none(fact.filed_date),
        "frame": fact.frame,
        "ingested_at": fact.ingested_at.isoformat(),
    }


class BigQueryStore:
    """Minimal BigQuery repository avoiding streaming insert charges via load jobs."""

    def __init__(
        self,
        *,
        project_id: str,
        dataset: str = "fintrace_sec",
        location: str = "us-central1",
        client: Any | None = None,
    ) -> None:
        self.project_id = project_id
        self.dataset = dataset
        self.location = location
        self._client = client

    def _get_client(self) -> Any:
        if self._client is None:
            from google.cloud import bigquery

            self._client = bigquery.Client(project=self.project_id, location=self.location)
        return self._client

    def table_id(self, table_name: str) -> str:
        """Return fully qualified `project.dataset.table` identifier."""
        return f"{self.project_id}.{self.dataset}.{table_name}"

    def ensure_schema(self, schema_path: Path = DEFAULT_BQ_SCHEMA_PATH) -> None:
        """Execute idempotent BigQuery DDL to create the dataset and tables."""
        ddl = (
            schema_path.read_text(encoding="utf-8")
            .replace("${PROJECT_ID}", self.project_id)
            .replace("${DATASET}", self.dataset)
            .replace("${LOCATION}", self.location)
        )
        client = self._get_client()
        for statement in ddl.split(";"):
            cleaned = statement.strip()
            if cleaned:
                client.query(cleaned, location=self.location).result()

    def _delete_by_values(self, table_name: str, column: str, values: Sequence[str]) -> None:
        if not values:
            return
        from google.cloud import bigquery

        table = self.table_id(table_name)
        sql = f"DELETE FROM `{table}` WHERE {column} IN UNNEST(@vals)"  # noqa: S608
        job_config = bigquery.QueryJobConfig(
            query_parameters=[bigquery.ArrayQueryParameter("vals", "STRING", list(values))]
        )
        self._get_client().query(sql, job_config=job_config, location=self.location).result()

    def _load_json_rows(self, table_name: str, rows: Sequence[dict[str, Any]]) -> int:
        if not rows:
            return 0
        from google.cloud import bigquery

        job_config = bigquery.LoadJobConfig(
            write_disposition=bigquery.WriteDisposition.WRITE_APPEND,
            source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
        )
        job = self._get_client().load_table_from_json(
            list(rows),
            self.table_id(table_name),
            job_config=job_config,
            location=self.location,
        )
        job.result()
        return len(rows)

    def upsert_company(self, company: CompanyMetadata) -> int:
        """Idempotently replace a company row via delete + FREE batch load job."""
        self._delete_by_values("companies", "cik", [company.cik])
        return self._load_json_rows("companies", [serialize_company(company)])

    def upsert_filings(self, filings: Sequence[FilingMetadata]) -> int:
        """Idempotently replace filing metadata rows via delete + FREE batch load job."""
        if not filings:
            return 0
        accessions = sorted({f.accession_number for f in filings})
        self._delete_by_values("filings", "accession_number", accessions)
        return self._load_json_rows("filings", [serialize_filing(f) for f in filings])

    def upsert_financial_facts(self, facts: Sequence[FinancialFact]) -> int:
        """Idempotently replace XBRL fact rows for affected accession numbers."""
        if not facts:
            return 0
        accessions = sorted({f.accession_number for f in facts})
        self._delete_by_values("financial_facts", "accession_number", accessions)
        loaded = self._load_json_rows("financial_facts", [serialize_fact(f) for f in facts])
        logger.info("Loaded %d normalized XBRL facts into BigQuery", loaded)
        return loaded

    def query_financial_facts(
        self,
        *,
        ticker: str | None = None,
        metric: str | None = None,
        fiscal_year: int | None = None,
        form_type: str | None = None,
        limit: int = 100,
    ) -> list[FinancialFact]:
        """Parameterized read-only query against `financial_facts`."""
        from google.cloud import bigquery

        filters: list[str] = []
        params: list[Any] = []
        if ticker:
            filters.append("ticker = @ticker")
            params.append(bigquery.ScalarQueryParameter("ticker", "STRING", ticker.upper()))
        if metric:
            filters.append("metric_name = @metric")
            params.append(bigquery.ScalarQueryParameter("metric", "STRING", metric.lower()))
        if fiscal_year is not None:
            filters.append("fiscal_year = @fiscal_year")
            params.append(bigquery.ScalarQueryParameter("fiscal_year", "INT64", fiscal_year))
        if form_type:
            filters.append("form_type = @form_type")
            params.append(bigquery.ScalarQueryParameter("form_type", "STRING", form_type.upper()))

        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
        bounded_limit = max(1, min(limit, 500))
        params.append(bigquery.ScalarQueryParameter("limit", "INT64", bounded_limit))

        sql = f"""
            SELECT fact_id, accession_number, cik, ticker, form_type, taxonomy, tag,
                   metric_name, value, unit, fiscal_year, fiscal_period, period_start,
                   period_end, filed_date, frame, ingested_at
            FROM `{self.table_id("financial_facts")}`
            {where_clause}
            ORDER BY fiscal_year DESC NULLS LAST, period_end DESC NULLS LAST, metric_name ASC
            LIMIT @limit
        """  # noqa: S608 — parameterized values with static filter clauses only.

        job_config = bigquery.QueryJobConfig(query_parameters=params)
        rows = self._get_client().query(sql, job_config=job_config, location=self.location).result()
        return [
            FinancialFact(
                fact_id=row["fact_id"],
                accession_number=row["accession_number"],
                cik=row["cik"],
                ticker=row["ticker"],
                form_type=row["form_type"],
                taxonomy=row["taxonomy"],
                tag=row["tag"],
                metric_name=row["metric_name"],
                value=float(row["value"]),
                unit=row["unit"],
                fiscal_year=row["fiscal_year"],
                fiscal_period=row["fiscal_period"],
                period_start=row["period_start"],
                period_end=row["period_end"],
                filed_date=row["filed_date"],
                frame=row["frame"],
                ingested_at=row["ingested_at"],
            )
            for row in rows
        ]

    def query_filings(
        self,
        *,
        ticker: str | None = None,
        form_type: str | None = None,
        limit: int = 20,
    ) -> list[FilingMetadata]:
        """Parameterized read-only query against `filings`."""
        from google.cloud import bigquery

        filters: list[str] = []
        params: list[Any] = []
        if ticker:
            filters.append("ticker = @ticker")
            params.append(bigquery.ScalarQueryParameter("ticker", "STRING", ticker.upper()))
        if form_type:
            filters.append("form_type = @form_type")
            params.append(bigquery.ScalarQueryParameter("form_type", "STRING", form_type.upper()))

        where_clause = f"WHERE {' AND '.join(filters)}" if filters else ""
        params.append(bigquery.ScalarQueryParameter("limit", "INT64", max(1, min(limit, 100))))

        sql = f"""
            SELECT accession_number, cik, ticker, form_type, filing_date, report_date,
                   primary_document, source_url, gcs_raw_uri, ingested_at
            FROM `{self.table_id("filings")}`
            {where_clause}
            ORDER BY filing_date DESC NULLS LAST, ingested_at DESC
            LIMIT @limit
        """  # noqa: S608 — parameterized values with static filter clauses only.

        job_config = bigquery.QueryJobConfig(query_parameters=params)
        rows = self._get_client().query(sql, job_config=job_config, location=self.location).result()
        return [
            FilingMetadata(
                accession_number=row["accession_number"],
                cik=row["cik"],
                ticker=row["ticker"],
                form_type=row["form_type"],
                filing_date=row["filing_date"],
                report_date=row["report_date"],
                primary_document=row["primary_document"],
                source_url=row["source_url"],
                gcs_raw_uri=row["gcs_raw_uri"],
                ingested_at=row["ingested_at"],
            )
            for row in rows
        ]
