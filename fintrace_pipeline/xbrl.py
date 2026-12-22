"""Normalize SEC EDGAR `companyfacts` XBRL JSON into canonical BigQuery rows."""

from __future__ import annotations

import hashlib
from datetime import UTC, date, datetime
from typing import Any

from fintrace_pipeline.models import FinancialFact

# Curated core US-GAAP metrics kept small and high-signal for demo analysis.
# Priority order per canonical metric avoids double-counting alternate tags.
CORE_US_GAAP_TAGS: dict[str, tuple[str, ...]] = {
    "revenue": (
        "RevenueFromContractWithCustomerExcludingAssessedTax",
        "Revenues",
        "SalesRevenueNet",
    ),
    "cost_of_revenue": ("CostOfRevenue", "CostOfGoodsAndServicesSold"),
    "gross_profit": ("GrossProfit",),
    "operating_income": ("OperatingIncomeLoss",),
    "net_income": ("NetIncomeLoss",),
    "diluted_eps": ("EarningsPerShareDiluted",),
    "total_assets": ("Assets",),
    "total_liabilities": ("Liabilities",),
    "stockholders_equity": ("StockholdersEquity",),
    "cash_and_equivalents": ("CashAndCashEquivalentsAtCarryingValue",),
    "long_term_debt": ("LongTermDebtNoncurrent", "LongTermDebt"),
    "operating_cash_flow": ("NetCashProvidedByUsedInOperatingActivities",),
    "capital_expenditures": ("PaymentsToAcquirePropertyPlantAndEquipment",),
}

# Precomputed tag -> canonical metric lookup
TAG_TO_METRIC: dict[str, str] = {
    tag: metric for metric, tags in CORE_US_GAAP_TAGS.items() for tag in tags
}


def list_supported_metrics() -> list[str]:
    """Return sorted canonical metric names exposed by the tool API."""
    return sorted(CORE_US_GAAP_TAGS.keys())


def _parse_date(raw: Any) -> date | None:
    if not raw or not isinstance(raw, str):
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


def _make_fact_id(
    accession_number: str,
    tag: str,
    unit: str,
    fiscal_year: int | None,
    fiscal_period: str | None,
    period_start: date | None,
    period_end: date | None,
) -> str:
    key = (
        f"{accession_number}|{tag}|{unit}|{fiscal_year}|"
        f"{fiscal_period}|{period_start}|{period_end}"
    )
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def normalize_company_facts(
    company_facts_payload: dict[str, Any],
    *,
    ticker: str,
    cik: str,
    accession_numbers: set[str] | None = None,
    form_types: tuple[str, ...] = ("10-K", "10-Q"),
    min_fiscal_year: int = 2022,
    ingested_at: datetime | None = None,
) -> list[FinancialFact]:
    """Extract deduplicated core US-GAAP facts from SEC `companyfacts` JSON."""
    timestamp = ingested_at or datetime.now(tz=UTC)
    allowed_forms = {ft.upper() for ft in form_types} if form_types else None
    facts_root = company_facts_payload.get("facts") or {}
    us_gaap = facts_root.get("us-gaap") or {}

    deduped: dict[str, FinancialFact] = {}
    upper_ticker = ticker.upper()
    padded_cik = cik.zfill(10)

    for tag, metric_name in TAG_TO_METRIC.items():
        tag_entry = us_gaap.get(tag)
        if not isinstance(tag_entry, dict):
            continue
        units_map = tag_entry.get("units") or {}
        for unit, rows in units_map.items():
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                accn = row.get("accn")
                val = row.get("val")
                if not accn or not isinstance(val, (int, float)) or isinstance(val, bool):
                    continue
                if accession_numbers is not None and accn not in accession_numbers:
                    continue

                form_type = str(row.get("form") or "").upper() or None
                if allowed_forms is not None and form_type not in allowed_forms:
                    continue

                fy_raw = row.get("fy")
                fiscal_year = int(fy_raw) if isinstance(fy_raw, int) else None
                if fiscal_year is not None and fiscal_year < min_fiscal_year:
                    continue

                fiscal_period = str(row.get("fp")) if row.get("fp") else None
                period_start = _parse_date(row.get("start"))
                period_end = _parse_date(row.get("end"))
                filed_date = _parse_date(row.get("filed"))
                frame = str(row.get("frame")) if row.get("frame") else None

                fact_id = _make_fact_id(
                    accn, tag, unit, fiscal_year, fiscal_period, period_start, period_end
                )
                deduped[fact_id] = FinancialFact(
                    fact_id=fact_id,
                    accession_number=accn,
                    cik=padded_cik,
                    ticker=upper_ticker,
                    form_type=form_type,
                    taxonomy="us-gaap",
                    tag=tag,
                    metric_name=metric_name,
                    value=float(val),
                    unit=str(unit),
                    fiscal_year=fiscal_year,
                    fiscal_period=fiscal_period,
                    period_start=period_start,
                    period_end=period_end,
                    filed_date=filed_date,
                    frame=frame,
                    ingested_at=timestamp,
                )

    return sorted(
        deduped.values(),
        key=lambda f: (
            f.ticker,
            f.metric_name,
            f.fiscal_year or 0,
            f.period_end or date.min,
            f.accession_number,
        ),
    )
