from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
import respx

from app.domain.types import RightsDecision, RightsUse
from app.ingest.http import LiveSourceSettings
from app.ingest.http_client import HttpxFetcher
from app.ingest.openalex import OpenAlexAdapter, WorkNotFoundError
from app.ingest.rights_matrix import RightsMatrix

API = "https://api.openalex.org"
DOI = "10.1234/abc"
CHECKED = datetime(2026, 12, 16, tzinfo=UTC)

WORK: dict[str, Any] = {
    "id": "https://openalex.org/W123",
    "doi": f"https://doi.org/{DOI}",
    "display_name": "Sparse routing for long documents",
    "title": "Sparse Routing for Long Documents",
    "publication_year": 2018,
    "authorships": [
        {"author": {"display_name": "A. Chen"}},
        {"author": {"display_name": "B. Ortiz"}},
    ],
    "referenced_works": ["https://openalex.org/W1", "https://openalex.org/W2"],
    "cited_by_count": 42,
    "counts_by_year": [{"year": 2019, "cited_by_count": 5}],
}


def _adapter(**kwargs: object) -> OpenAlexAdapter:
    settings = LiveSourceSettings()
    fetcher = HttpxFetcher(settings, sleep=lambda _: None)
    return OpenAlexAdapter(None, fetcher=fetcher, settings=settings, **kwargs)  # type: ignore[arg-type]


@respx.mock
def test_live_doi_lookup_uses_the_polite_pool_and_records_the_query() -> None:
    route = respx.get(f"{API}/works/doi:{DOI}").mock(
        return_value=httpx.Response(200, json=WORK)
    )
    adapter = _adapter(mailto="curator@example.org")

    match = adapter.lookup(doi=f"https://doi.org/{DOI}")

    assert route.call_count == 1
    assert route.calls[0].request.url.params["mailto"] == "curator@example.org"
    assert match.work_id == "https://openalex.org/W123"
    assert match.matched_by == ("doi",)
    assert match.references == ("https://openalex.org/W1", "https://openalex.org/W2")
    log = adapter.last_retrieval()
    assert log.query == f"doi:{DOI}"
    assert log.retrieved_at is not None
    assert adapter.checkpoint().retrieved_at == log.retrieved_at


@respx.mock
def test_live_title_lookup_searches_and_reports_author_overlap() -> None:
    route = respx.get(f"{API}/works").mock(
        return_value=httpx.Response(200, json={"meta": {"count": 1}, "results": [WORK]})
    )
    adapter = _adapter(mailto="curator@example.org")

    match = adapter.lookup(title="Sparse routing for long documents", authors=("A. Chen", "Z. Wu"))

    params = route.calls[0].request.url.params
    assert params["search"] == "Sparse routing for long documents"
    assert params["mailto"] == "curator@example.org"
    assert match.matched_by == ("title",)
    assert match.author_overlap == ("A. Chen",)
    assert "Sparse Routing for Long Documents" in match.title_variants


@respx.mock
def test_live_work_is_fetched_by_its_openalex_url() -> None:
    route = respx.get(f"{API}/works/W123").mock(return_value=httpx.Response(200, json=WORK))
    adapter = _adapter()

    work = adapter.historical_view("https://openalex.org/W123")

    assert route.call_count == 1
    assert work.cited_by_count is None
    assert work.counts_by_year == ()
    assert work.referenced_works == ("https://openalex.org/W1", "https://openalex.org/W2")


@respx.mock
async def test_live_discover_pages_with_a_cursor() -> None:
    route = respx.get(f"{API}/works").mock(
        return_value=httpx.Response(
            200,
            json={"meta": {"next_cursor": "page-2"}, "results": [WORK]},
        )
    )
    adapter = _adapter(query="sparse routing")

    page = await adapter.discover()

    params = route.calls[0].request.url.params
    assert params["search"] == "sparse routing"
    assert params["cursor"] == "*"
    assert page.external_ids == ("https://openalex.org/W123",)
    assert page.next_cursor == "page-2"
    assert adapter.last_retrieval().query == "sparse routing"

    await adapter.discover(page.next_cursor)

    assert route.calls[1].request.url.params["cursor"] == "page-2"


@respx.mock
async def test_live_fetch_metadata_normalizes_one_shape() -> None:
    respx.get(f"{API}/works/W123").mock(return_value=httpx.Response(200, json=WORK))
    adapter = _adapter()

    record = await adapter.normalize(await adapter.fetch_metadata("https://openalex.org/W123"))

    assert record.external_id == "https://openalex.org/W123"
    assert record.title == "Sparse routing for long documents"
    assert record.authors == ("A. Chen", "B. Ortiz")
    assert record.year == 2018
    assert record.fields["doi"] == f"https://doi.org/{DOI}"
    assert record.fields["retrieved_at"] is not None


@respx.mock
def test_live_429_is_retried_then_succeeds() -> None:
    route = respx.get(f"{API}/works/doi:{DOI}").mock(
        side_effect=[httpx.Response(429), httpx.Response(200, json=WORK)]
    )
    adapter = _adapter()

    match = adapter.lookup(doi=DOI)

    assert route.call_count == 2
    assert match.work_id == "https://openalex.org/W123"


@respx.mock
def test_live_lookup_records_per_artefact_rights() -> None:
    respx.get(f"{API}/works/doi:{DOI}").mock(return_value=httpx.Response(200, json=WORK))
    matrix = RightsMatrix()
    settings = LiveSourceSettings()
    adapter = OpenAlexAdapter(
        None,
        fetcher=HttpxFetcher(settings, sleep=lambda _: None),
        settings=settings,
        rights=matrix,
        rights_checked_at=CHECKED,
    )

    adapter.lookup(doi=DOI)

    records = matrix.records("https://openalex.org/W123")
    decisions = {record.use: record.decision for record in records}
    assert decisions[RightsUse.METADATA_INDEXING] is RightsDecision.ALLOWED
    assert decisions[RightsUse.REDISTRIBUTION] is RightsDecision.UNKNOWN
    assert "OpenAlex API terms of service" in records[0].basis
    assert "2026-12-16" in records[0].basis


@respx.mock
def test_live_404_is_reported_as_work_not_found() -> None:
    respx.get(f"{API}/works/doi:{DOI}").mock(
        return_value=httpx.Response(404, json={"error": "Work not found"})
    )

    with pytest.raises(WorkNotFoundError):
        _adapter().lookup(doi=DOI)


@respx.mock
async def test_live_discovery_records_rights_for_each_result() -> None:
    other = {**WORK, "id": "https://openalex.org/W124"}
    respx.get(f"{API}/works").mock(
        return_value=httpx.Response(200, json={"meta": {}, "results": [WORK, other]})
    )
    matrix = RightsMatrix()
    adapter = _adapter(rights=matrix, rights_checked_at=CHECKED, query="sparse routing")

    await adapter.discover()

    assert (
        matrix.decision("https://openalex.org/W123", RightsUse.METADATA_INDEXING)
        is RightsDecision.ALLOWED
    )
    assert (
        matrix.decision("https://openalex.org/W124", RightsUse.REDISTRIBUTION)
        is RightsDecision.UNKNOWN
    )


@respx.mock
def test_live_title_search_records_rights_for_every_result() -> None:
    other = {**WORK, "id": "https://openalex.org/W124"}
    respx.get(f"{API}/works").mock(
        return_value=httpx.Response(200, json={"results": [WORK, other]})
    )
    matrix = RightsMatrix()
    adapter = _adapter(rights=matrix, rights_checked_at=CHECKED)

    adapter.lookup(title="Sparse routing for long documents")

    assert (
        matrix.decision("https://openalex.org/W124", RightsUse.METADATA_INDEXING)
        is RightsDecision.ALLOWED
    )
