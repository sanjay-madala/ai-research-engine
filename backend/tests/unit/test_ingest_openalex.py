from __future__ import annotations

from pathlib import Path

import pytest

from app.ingest.openalex import OpenAlexAdapter, WorkNotFoundError

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "corpus" / "openalex"


def _adapter() -> OpenAlexAdapter:
    return OpenAlexAdapter(FIXTURE_ROOT)


def test_doi_is_resolved_in_all_common_forms() -> None:
    adapter = _adapter()

    for doi in ("10.1234/abc", "https://doi.org/10.1234/abc", "doi:10.1234/abc"):
        match = adapter.lookup(doi=doi)
        assert match.work_id == "https://openalex.org/W123"
        assert "doi" in match.matched_by


def test_title_variants_are_matched_case_insensitively() -> None:
    adapter = _adapter()

    match = adapter.lookup(title="SPARSE ROUTING LONG DOCUMENTS")

    assert match.work_id == "https://openalex.org/W123"
    assert "title" in match.matched_by
    assert "Sparse Routing for Long Documents" in match.title_variants


def test_author_overlap_is_reported() -> None:
    adapter = _adapter()

    match = adapter.lookup(title="Sparse routing for long documents", authors=("A. Chen", "Z. Wu"))

    assert match.author_overlap == ("A. Chen",)


def test_references_are_returned_for_discovery_only() -> None:
    adapter = _adapter()
    match = adapter.lookup(doi="10.1234/abc")

    assert match.references == ("https://openalex.org/W1", "https://openalex.org/W2")
    links = adapter.citation_links(match.work_id)
    assert [(link.target_id, link.use) for link in links] == [
        ("https://openalex.org/W1", "discovery_only"),
        ("https://openalex.org/W2", "discovery_only"),
    ]


def test_historical_view_drops_present_day_counts() -> None:
    adapter = _adapter()

    historical = adapter.historical_view("https://openalex.org/W123")

    assert historical.cited_by_count is None
    assert historical.counts_by_year == ()
    assert historical.referenced_works == ("https://openalex.org/W1", "https://openalex.org/W2")


async def test_query_matching_requires_every_token() -> None:
    adapter = _adapter()

    page = await adapter.discover(query="sparse protein")

    assert page.external_ids == ()


async def test_discover_records_query_and_retrieval_date() -> None:
    adapter = _adapter()

    page = await adapter.discover(query="sparse routing")

    assert page.external_ids == ("https://openalex.org/W123",)
    log = adapter.last_retrieval()
    assert log.query == "sparse routing"
    assert log.retrieved_at is not None
    assert adapter.checkpoint().retrieved_at == log.retrieved_at


def test_unknown_doi_is_reported() -> None:
    with pytest.raises(WorkNotFoundError):
        _adapter().lookup(doi="10.9999/nope")
