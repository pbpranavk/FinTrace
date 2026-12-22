"""Minimal stdlib HTML-to-text extractor and deterministic overlapping chunker."""

from __future__ import annotations

import hashlib
import re
from html.parser import HTMLParser

from fintrace_pipeline.models import FilingChunk, FilingMetadata

_SKIP_TAGS = {"script", "style", "noscript", "head"}
_BLOCK_TAGS = {
    "p",
    "div",
    "br",
    "tr",
    "li",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "section",
    "article",
    "table",
}
_ITEM_HEADING_RE = re.compile(
    r"^\s*(item\s+\d+[a-z]?\.?\s*[-—–:]?\s*[^\n]{0,80})",
    re.IGNORECASE,
)
_WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
_MULTI_NEWLINE_RE = re.compile(r"\n{3,}")


class _HTMLTextExtractor(HTMLParser):
    """Lightweight HTML text extractor using only the Python standard library."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        lower = tag.lower()
        if lower in _SKIP_TAGS:
            self._skip_depth += 1
        elif lower in _BLOCK_TAGS and self._skip_depth == 0:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif lower in _BLOCK_TAGS and self._skip_depth == 0:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._parts.append(data)

    def get_text(self) -> str:
        raw = "".join(self._parts)
        lines = [_WHITESPACE_RE.sub(" ", line).strip() for line in raw.splitlines()]
        joined = "\n".join(line for line in lines if line)
        return _MULTI_NEWLINE_RE.sub("\n\n", joined).strip()


def html_to_text(raw_content: str) -> str:
    """Convert raw SEC filing HTML/SGML/text into normalized plain text."""
    stripped = raw_content.strip()
    if not stripped:
        return ""
    if "<" not in stripped or ">" not in stripped:
        lines = [_WHITESPACE_RE.sub(" ", line).strip() for line in stripped.splitlines()]
        return "\n".join(line for line in lines if line)
    parser = _HTMLTextExtractor()
    parser.feed(stripped)
    parser.close()
    return parser.get_text()


def _detect_section(text: str, default: str) -> str:
    for line in text.splitlines()[:3]:
        match = _ITEM_HEADING_RE.match(line)
        if match:
            return match.group(1).strip()[:100]
    return default


def make_chunk_id(accession_number: str, chunk_index: int, content: str) -> str:
    """Return a stable deterministic ID so re-ingestion stays idempotent."""
    raw_key = f"{accession_number}:{chunk_index}:{content[:128]}".encode()
    digest = hashlib.sha256(raw_key).hexdigest()
    return f"{accession_number}-{chunk_index:04d}-{digest[:12]}"


def chunk_filing_text(
    filing: FilingMetadata,
    raw_content: str,
    *,
    chunk_size: int = 1200,
    chunk_overlap: int = 150,
    max_chunks: int = 100,
    min_chunk_chars: int = 80,
) -> list[FilingChunk]:
    """Split filing text into overlapping chunks capped at `max_chunks` for cost control."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise ValueError("chunk_overlap must satisfy 0 <= chunk_overlap < chunk_size")
    if max_chunks <= 0:
        return []

    plain_text = html_to_text(raw_content)
    if not plain_text:
        return []

    chunks: list[FilingChunk] = []
    start = 0
    total_len = len(plain_text)
    current_section = "filing_body"
    step = chunk_size - chunk_overlap

    while start < total_len and len(chunks) < max_chunks:
        end = min(start + chunk_size, total_len)
        window = plain_text[start:end]

        if end < total_len:
            # Prefer snapping to a paragraph or sentence boundary near the end.
            break_pos = max(window.rfind("\n"), window.rfind(". "))
            if break_pos > chunk_size // 2:
                end = start + break_pos + 1
                window = plain_text[start:end]

        cleaned = window.strip()
        if len(cleaned) >= min_chunk_chars or (len(chunks) == 0 and cleaned):
            current_section = _detect_section(cleaned, current_section)
            idx = len(chunks)
            chunks.append(
                FilingChunk(
                    chunk_id=make_chunk_id(filing.accession_number, idx, cleaned),
                    accession_number=filing.accession_number,
                    cik=filing.cik,
                    ticker=filing.ticker,
                    form_type=filing.form_type,
                    filing_date=filing.filing_date,
                    section=current_section,
                    chunk_index=idx,
                    content=cleaned,
                    source_url=filing.source_url,
                    gcs_raw_uri=filing.gcs_raw_uri,
                )
            )

        if end >= total_len:
            break
        start = max(start + step, end - chunk_overlap)

    return chunks
