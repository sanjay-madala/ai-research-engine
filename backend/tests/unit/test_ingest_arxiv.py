from __future__ import annotations

from pathlib import Path

import pytest

from app.ingest.arxiv import ArxivAdapter, parse_identifier
from app.ingest.retry import VersionUnavailableError

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "corpus" / "arxiv"


def _adapter() -> ArxivAdapter:
    return ArxivAdapter(FIXTURE_ROOT)


def test_identifier_split_preserves_base_and_suffix() -> None:
    assert parse_identifier("2401.01234v2") == ("2401.01234", "v2")
    assert parse_identifier("2401.01234") == ("2401.01234", None)


def test_invalid_identifier_is_rejected() -> None:
    with pytest.raises(ValueError):
        parse_identifier("not-an-arxiv-id")


async def test_discover_lists_base_ids() -> None:
    page = await _adapter().discover()

    assert page.external_ids == ("2401.01234", "2401.05678")


def test_all_versions_are_listed_separately() -> None:
    adapter = _adapter()

    assert adapter.available_versions("2401.01234") == ["v1", "v2"]
    assert adapter.available_versions("2401.05678") == ["v1"]


async def test_each_version_resolves_to_its_own_payload() -> None:
    adapter = _adapter()

    v1 = await adapter.fetch_version("2401.01234", "v1")
    v2 = await adapter.fetch_version("2401.01234", "v2")

    assert b"2401.01234v1" in v1.payload
    assert b"2401.01234v2" in v2.payload
    assert v1.revision == "v1"
    assert v2.revision == "v2"


async def test_old_version_is_never_substituted_with_newest() -> None:
    adapter = _adapter()

    v1 = await adapter.normalize(await adapter.fetch_version("2401.01234", "v1"))

    assert v1.title == "Sparse routing for long documents"
    assert v1.fields["pdf_url"] == "http://arxiv.org/pdf/2401.01234v1"
    assert v1.url == "http://arxiv.org/abs/2401.01234v1"


async def test_missing_version_is_unavailable_not_latest() -> None:
    adapter = _adapter()

    with pytest.raises(VersionUnavailableError):
        await adapter.fetch_version("2401.01234", "v9")


async def test_normalize_keeps_base_id_and_suffix() -> None:
    adapter = _adapter()

    record = await adapter.normalize(await adapter.fetch_version("2401.01234", "v2"))

    assert record.external_id == "2401.01234"
    assert record.revision == "v2"
    assert record.fields["base_id"] == "2401.01234"
    assert record.fields["version_suffix"] == "v2"
    assert record.authors == ("A. Chen", "B. Ortiz", "C. Ito")
    assert record.public_time is not None
    assert record.year == 2024


async def test_fetch_metadata_is_explicit_about_which_version() -> None:
    adapter = _adapter()

    raw = await adapter.fetch_metadata("2401.01234")

    assert raw.revision == "v2"
    record = await adapter.normalize(raw)
    assert record.revision == "v2"
