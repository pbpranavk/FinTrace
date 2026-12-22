"""Offline unit tests for US2 chunking, XBRL normalization, and SEC EDGAR helpers."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from fintrace_pipeline.chunking import chunk_filing_text, html_to_text
from fintrace_pipeline.models import FilingMetadata
from fintrace_pipeline.sec_edgar import (
    build_archive_url,
    extract_company_metadata,
    select_filings_from_submissions,
)
from fintrace_pipeline.xbrl import list_supported_metrics, normalize_company_facts


def _sample_filing() -> FilingMetadata:
    return FilingMetadata(
        accession_number="0000320193-24-000123",
        cik="0000320193",
        ticker="AAPL",
        form_type="10-K",
        filing_date=date(2024, 11, 1),
        source_url="https://www.sec.gov/Archives/edgar/data/320193/000032019324000123/aapl.htm",
    )


def test_html_to_text_strips_scripts_and_preserves_blocks() -> None:
    raw = (
        "<html><head><style>.x{color:red}</style></head>"
        "<body><h1>Item 1A. Risk Factors</h1><script>alert(1)</script>"
        "<p>Supply chain disruptions could impact revenue.</p></body></html>"
    )
    text = html_to_text(raw)
    assert "Item 1A. Risk Factors" in text
    assert "Supply chain disruptions could impact revenue." in text
    assert "alert(1)" not in text
    assert "color:red" not in text


def test_chunk_filing_text_is_deterministic_and_respects_max_chunks() -> None:
    body = "Item 7. MD&A\n" + ("Gross margin improved due to services mix. " * 120)
    filing = _sample_filing()

    first = chunk_filing_text(filing, body, chunk_size=300, chunk_overlap=50, max_chunks=3)
    second = chunk_filing_text(filing, body, chunk_size=300, chunk_overlap=50, max_chunks=3)

    assert len(first) == 3
    assert [c.chunk_id for c in first] == [c.chunk_id for c in second]
    assert first[0].section.startswith("Item 7")
    assert all(c.accession_number == filing.accession_number for c in first)


def test_chunk_filing_text_rejects_invalid_overlap() -> None:
    with pytest.raises(ValueError, match="chunk_overlap"):
        chunk_filing_text(_sample_filing(), "hello", chunk_size=100, chunk_overlap=100)


def test_select_filings_from_submissions_and_company_metadata() -> None:
    submissions = {
        "name": "Apple Inc.",
        "sic": "3571",
        "tickers": ["AAPL"],
        "filings": {
            "recent": {
                "form": ["8-K", "10-K", "10-Q"],
                "accessionNumber": ["0001-24-000001", "0001-24-000002", "0001-24-000003"],
                "filingDate": ["2024-11-05", "2024-11-01", "2024-08-02"],
                "reportDate": ["2024-11-05", "2024-09-28", "2024-06-29"],
                "primaryDocument": ["f8k.htm", "f10k.htm", "f10q.htm"],
            }
        },
    }
    company = extract_company_metadata(
        submissions, cik="320193", ticker="aapl", updated_at=datetime(2024, 11, 2, tzinfo=UTC)
    )
    assert company.cik == "0000320193"
    assert company.ticker == "AAPL"
    assert company.name == "Apple Inc."

    selected = select_filings_from_submissions(
        submissions, cik="320193", ticker="AAPL", form_types=("10-K",), limit=2
    )
    assert len(selected) == 1
    assert selected[0].accession_number == "0001-24-000002"
    assert selected[0].source_url == build_archive_url("0000320193", "0001-24-000002", "f10k.htm")


def test_normalize_company_facts_filters_and_deduplicates() -> None:
    row = {
        "accn": "0000320193-24-000123",
        "val": 391035000000,
        "form": "10-K",
        "fy": 2024,
        "fp": "FY",
        "start": "2023-10-01",
        "end": "2024-09-28",
        "filed": "2024-11-01",
        "frame": "CY2024",
    }
    payload = {
        "facts": {
            "us-gaap": {
                "RevenueFromContractWithCustomerExcludingAssessedTax": {
                    "units": {"USD": [row, dict(row)]}  # duplicate
                },
                "NetIncomeLoss": {
                    "units": {
                        "USD": [
                            {**row, "fy": 2020, "val": 57411000000},  # below min_fiscal_year
                            {**row, "val": 93736000000},
                        ]
                    }
                },
                "IgnoredCustomTag": {"units": {"USD": [row]}},
            }
        }
    }
    facts = normalize_company_facts(
        payload,
        ticker="AAPL",
        cik="320193",
        accession_numbers={"0000320193-24-000123"},
        min_fiscal_year=2022,
    )
    assert len(facts) == 2
    by_metric = {f.metric_name: f for f in facts}
    assert by_metric["revenue"].value == 391035000000.0
    assert by_metric["net_income"].value == 93736000000.0
    assert "revenue" in list_supported_metrics()
