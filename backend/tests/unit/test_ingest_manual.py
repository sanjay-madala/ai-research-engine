from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.domain.errors import InvalidScientificInput, RightsDenied
from app.domain.types import RightsUse
from app.ingest.adapter import NormalizedRecord
from app.ingest.manual import ManualImport, ManualImportAdapter, benchmark_snapshot_records

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "corpus" / "manual"


def _adapter() -> ManualImportAdapter:
    return ManualImportAdapter(FIXTURE_ROOT)


def _record(**overrides: object) -> ManualImport:
    base: dict[str, object] = {
        "doi": None,
        "url": None,
        "pdf_path": None,
        "attribution": "J. Doe",
        "source": "curator upload",
        "availability_date": "2026-01-05",
        "verified": False,
        "permitted_uses": (),
        "unpermitted_uses": (),
    }
    base.update(overrides)
    return ManualImport.model_validate(base)


def test_doi_url_or_pdf_is_accepted() -> None:
    assert _record(doi="10.5555/x").identifier == "10.5555/x"
    assert _record(url="https://example.org/x").identifier == "https://example.org/x"
    assert _record(pdf_path="uploads/x.pdf").identifier == "uploads/x.pdf"


def test_record_without_any_locator_is_rejected() -> None:
    with pytest.raises(InvalidScientificInput):
        _record()


async def test_manual_records_are_marked_unverified() -> None:
    adapter = _adapter()

    normalized = await adapter.normalize(await adapter.fetch_metadata("10.5555/manual.1"))

    assert normalized.verified is False
    assert normalized.fields["attribution"] == "Jane Doe"
    assert normalized.fields["source"] == "curator upload"
    assert normalized.fields["availability_date"] == "2026-01-05"
    assert normalized.fields["permitted_uses"] == ["metadata_indexing", "local_storage"]
    assert normalized.year == 2026


async def test_unverified_records_are_isolated_from_benchmark_snapshots() -> None:
    adapter = _adapter()
    manual = await adapter.normalize(await adapter.fetch_metadata("10.5555/manual.1"))
    verified = manual.model_copy(update={"verified": True})

    assert benchmark_snapshot_records([manual]) == []
    assert benchmark_snapshot_records([manual, verified]) == [verified]


def test_rights_come_from_declared_permitted_uses() -> None:
    adapter = _adapter()
    record = adapter.record("10.5555/manual.1")
    rights = adapter.rights_for(record.identifier)

    adapter.check_right(record.identifier, RightsUse.METADATA_INDEXING)
    with pytest.raises(RightsDenied):
        adapter.check_right(record.identifier, RightsUse.MODEL_PROCESSING)
    with pytest.raises(RightsDenied):
        adapter.check_right(record.identifier, RightsUse.EXECUTION)
    assert rights


def test_rights_checked_at_is_the_declared_check_time() -> None:
    adapter = _adapter()

    records = adapter.rights_for("10.5555/manual.1")

    assert {record.checked_at for record in records} == {
        datetime(2026, 1, 6, 9, 30, tzinfo=UTC)
    }


async def test_pdf_only_import_is_supported() -> None:
    adapter = _adapter()

    normalized = await adapter.normalize(await adapter.fetch_metadata("uploads/scan-0042.pdf"))

    assert normalized.external_id == "uploads/scan-0042.pdf"
    assert normalized.fields["source"] == "supplied PDF"


async def test_discover_lists_manual_records() -> None:
    page = await _adapter().discover()

    assert page.external_ids == ("10.5555/manual.1", "uploads/scan-0042.pdf")


def test_benchmark_filter_keeps_verified_records_only() -> None:
    verified = NormalizedRecord(source="manual", external_id="x", revision="v1", verified=True)
    unverified = verified.model_copy(update={"external_id": "y", "verified": False})

    assert benchmark_snapshot_records([unverified, verified]) == [verified]
