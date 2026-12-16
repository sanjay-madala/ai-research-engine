from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx

from app.domain.errors import RightsDenied
from app.domain.types import RightsDecision, RightsUse
from app.ingest.arxiv import ArxivAdapter, parse_identifier
from app.ingest.http import LiveSourceSettings, PermissionDenied
from app.ingest.http_client import HttpxFetcher
from app.ingest.retry import VersionUnavailableError
from app.ingest.rights_matrix import RightsMatrix
from app.shared.rights import RightsRecord, require_right

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "corpus" / "arxiv"
V1_XML = (FIXTURE_ROOT / "2401.01234v1.xml").read_bytes()
V2_XML = (FIXTURE_ROOT / "2401.01234v2.xml").read_bytes()
API = "https://export.arxiv.org/api/query"
CHECKED = datetime(2026, 12, 16, tzinfo=UTC)

ENTRY_A = (
    "<entry><id>http://arxiv.org/abs/2401.01234v1</id>"
    "<published>2024-01-02T00:00:00Z</published><updated>2024-01-02T00:00:00Z</updated>"
    "<title>A</title><summary>s</summary><author><name>A. Chen</name></author>"
    '<link href="http://arxiv.org/abs/2401.01234v1" rel="alternate"/></entry>'
)
ENTRY_B = (
    "<entry><id>http://arxiv.org/abs/2401.05678v1</id>"
    "<published>2024-03-04T00:00:00Z</published><updated>2024-03-04T00:00:00Z</updated>"
    "<title>B</title><summary>s</summary><author><name>B. Ortiz</name></author>"
    '<link href="http://arxiv.org/abs/2401.05678v1" rel="alternate"/></entry>'
)
ENTRY_LEGACY = (
    "<entry><id>http://arxiv.org/abs/hep-th/9901001v1</id>"
    "<published>1999-01-01T00:00:00Z</published><updated>1999-01-02T00:00:00Z</updated>"
    "<title>Old paper</title><summary>s</summary><author><name>Old Author</name></author>"
    '<link href="http://arxiv.org/abs/hep-th/9901001v1" rel="alternate"/></entry>'
)


def _feed(*entries: str) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<feed xmlns="http://www.w3.org/2005/Atom">{"".join(entries)}</feed>'
    ).encode()


def _adapter(**kwargs: object) -> ArxivAdapter:
    settings = LiveSourceSettings()
    fetcher = HttpxFetcher(settings, sleep=lambda _: None)
    return ArxivAdapter(None, fetcher=fetcher, settings=settings, **kwargs)  # type: ignore[arg-type]


@respx.mock
async def test_live_fetch_version_keeps_base_id_and_version_suffix() -> None:
    route = respx.get(API).mock(return_value=httpx.Response(200, content=V1_XML))
    adapter = _adapter()

    raw = await adapter.fetch_version("2401.01234", "v1")
    record = await adapter.normalize(raw)

    assert route.call_count == 1
    assert route.calls[0].request.url.params["id_list"] == "2401.01234v1"
    assert record.external_id == "2401.01234"
    assert record.revision == "v1"
    assert record.fields["base_id"] == "2401.01234"
    assert record.fields["version_suffix"] == "v1"
    assert record.fields["pdf_url"] == "http://arxiv.org/pdf/2401.01234v1"
    assert record.url == "http://arxiv.org/abs/2401.01234v1"


@respx.mock
async def test_live_v2_shape_is_parsed_with_publication_dates() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, content=V2_XML))
    adapter = _adapter()

    record = await adapter.normalize(await adapter.fetch_version("2401.01234", "v2"))

    assert record.revision == "v2"
    assert record.title == "Sparse routing for long documents, revised"
    assert record.public_time == datetime(2024, 1, 2, tzinfo=UTC)
    assert record.year == 2024
    assert record.authors == ("A. Chen", "B. Ortiz", "C. Ito")


@respx.mock
async def test_live_response_for_another_version_is_never_substituted() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, content=V2_XML))
    adapter = _adapter()

    with pytest.raises(VersionUnavailableError):
        await adapter.fetch_version("2401.01234", "v1")


@respx.mock
async def test_live_fetch_metadata_requests_the_base_id() -> None:
    route = respx.get(API).mock(return_value=httpx.Response(200, content=V2_XML))
    adapter = _adapter()

    raw = await adapter.fetch_metadata("2401.01234")

    assert route.calls[0].request.url.params["id_list"] == "2401.01234"
    assert raw.revision == "v2"


@respx.mock
async def test_live_available_versions_reports_the_api_version() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, content=V2_XML))

    assert _adapter().available_versions("2401.01234") == ["v2"]


@respx.mock
async def test_live_429_is_retried_then_succeeds() -> None:
    route = respx.get(API).mock(
        side_effect=[httpx.Response(429), httpx.Response(200, content=V1_XML)]
    )
    adapter = _adapter()

    raw = await adapter.fetch_version("2401.01234", "v1")

    assert route.call_count == 2
    assert raw.revision == "v1"


@respx.mock
async def test_live_403_stops_after_one_attempt() -> None:
    route = respx.get(API).mock(return_value=httpx.Response(403))
    adapter = _adapter()

    with pytest.raises(PermissionDenied):
        await adapter.fetch_version("2401.01234", "v1")

    assert route.call_count == 1


@respx.mock
async def test_live_discover_pages_the_atom_search() -> None:
    route = respx.get(API).mock(return_value=httpx.Response(200, content=_feed(ENTRY_A, ENTRY_B)))
    adapter = _adapter(query="sparse routing")

    page = await adapter.discover()

    params = route.calls[0].request.url.params
    assert params["search_query"] == "all:sparse routing"
    assert params["start"] == "0"
    assert params["max_results"] == "10"
    assert page.external_ids == ("2401.01234", "2401.05678")
    assert page.next_cursor is None


@respx.mock
async def test_live_discover_resumes_from_the_cursor() -> None:
    route = respx.get(API).mock(return_value=httpx.Response(200, content=_feed(ENTRY_A)))
    adapter = _adapter(query="sparse routing")

    await adapter.discover("10")

    assert route.calls[0].request.url.params["start"] == "10"


async def test_live_discover_without_a_query_is_a_programming_error() -> None:
    with pytest.raises(ValueError):
        await _adapter().discover()


@respx.mock
async def test_live_fetch_records_per_artefact_rights() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, content=V1_XML))
    matrix = RightsMatrix()
    settings = LiveSourceSettings()
    adapter = ArxivAdapter(
        None,
        fetcher=HttpxFetcher(settings, sleep=lambda _: None),
        settings=settings,
        rights=matrix,
        rights_checked_at=CHECKED,
    )

    await adapter.fetch_version("2401.01234", "v1")

    records = matrix.records("2401.01234v1")
    decisions = {record.use: record.decision for record in records}
    assert decisions[RightsUse.METADATA_INDEXING] is RightsDecision.ALLOWED
    assert decisions[RightsUse.LOCAL_STORAGE] is RightsDecision.ALLOWED
    assert decisions[RightsUse.MODEL_PROCESSING] is RightsDecision.UNKNOWN
    assert "arXiv API terms of use" in records[0].basis
    assert "2026-12-16" in records[0].basis
    assert records[0].checked_at == CHECKED
    assert adapter.rights_for("2401.01234v1") == records
    with pytest.raises(RightsDenied):
        require_right(records, RightsUse.MODEL_PROCESSING)


def test_legacy_identifiers_keep_the_archive_prefix_and_version() -> None:
    assert parse_identifier("hep-th/9901001v2") == ("hep-th/9901001", "v2")
    assert parse_identifier("math.GT/0309136") == ("math.GT/0309136", None)


@respx.mock
async def test_live_discover_parses_legacy_style_ids() -> None:
    respx.get(API).mock(
        return_value=httpx.Response(200, content=_feed(ENTRY_LEGACY, ENTRY_A))
    )
    adapter = _adapter(query="old papers")

    page = await adapter.discover()

    assert page.external_ids == ("hep-th/9901001", "2401.01234")


@respx.mock
async def test_live_fetch_version_for_a_legacy_id_requests_the_full_id() -> None:
    route = respx.get(API).mock(return_value=httpx.Response(200, content=_feed(ENTRY_LEGACY)))
    adapter = _adapter()

    raw = await adapter.fetch_version("hep-th/9901001", "v1")

    assert route.calls[0].request.url.params["id_list"] == "hep-th/9901001v1"
    assert raw.external_id == "hep-th/9901001"
    assert raw.revision == "v1"


@respx.mock
async def test_live_discovery_records_rights_for_each_listed_artefact() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, content=_feed(ENTRY_A, ENTRY_B)))
    matrix = RightsMatrix()
    settings = LiveSourceSettings()
    adapter = ArxivAdapter(
        None,
        fetcher=HttpxFetcher(settings, sleep=lambda _: None),
        settings=settings,
        rights=matrix,
        query="sparse routing",
        rights_checked_at=CHECKED,
    )

    await adapter.discover()

    assert matrix.decision("2401.01234v1", RightsUse.METADATA_INDEXING) is (
        RightsDecision.ALLOWED
    )
    assert matrix.decision("2401.05678v1", RightsUse.MODEL_PROCESSING) is (
        RightsDecision.UNKNOWN
    )


def _rights_adapter(matrix: RightsMatrix) -> ArxivAdapter:
    settings = LiveSourceSettings()
    return ArxivAdapter(
        None,
        fetcher=HttpxFetcher(settings, sleep=lambda _: None),
        settings=settings,
        rights=matrix,
        rights_checked_at=CHECKED,
    )


@respx.mock
async def test_checkpoint_reports_the_recorded_rights_decision() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, content=V1_XML))
    adapter = _rights_adapter(RightsMatrix())

    await adapter.fetch_version("2401.01234", "v1")
    checkpoint = adapter.checkpoint()

    assert checkpoint.rights_status is RightsDecision.ALLOWED
    assert adapter.checkpoints.get("arxiv") == checkpoint


@respx.mock
async def test_checkpoint_reports_a_denied_decision_rather_than_allowed() -> None:
    respx.get(API).mock(return_value=httpx.Response(200, content=V1_XML))
    matrix = RightsMatrix()
    matrix.record(
        "2401.01234v1",
        RightsRecord(
            use=RightsUse.METADATA_INDEXING,
            decision=RightsDecision.DENIED,
            basis="test denial",
            checked_at=CHECKED,
            responsible_role="curator",
        ),
    )
    adapter = _rights_adapter(matrix)

    await adapter.fetch_version("2401.01234", "v1")

    assert adapter.checkpoint().rights_status is RightsDecision.DENIED
