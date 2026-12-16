from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.ingest.code_data import CodeDataAdapter
from app.ingest.retry import VersionUnavailableError

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "corpus" / "code_data"


def _adapter() -> CodeDataAdapter:
    return CodeDataAdapter(FIXTURE_ROOT)


def test_complete_record_is_verified() -> None:
    adapter = _adapter()
    record = adapter.record("https://github.com/example/sparse-routing")

    verdict = adapter.verify_association(record)

    assert verdict.verified
    assert verdict.reason == "variant_evidence_present"
    assert verdict.missing == ()


def test_repository_match_alone_is_insufficient() -> None:
    adapter = _adapter()
    record = adapter.record("https://github.com/example/unrelated")

    verdict = adapter.verify_association(record)

    assert not verdict.verified
    assert verdict.reason == "repository_match_only"
    assert "commit" in verdict.missing
    assert "license" in verdict.missing
    assert "implementation_evidence" in verdict.missing


def test_commit_without_variant_evidence_is_not_verified() -> None:
    adapter = _adapter()
    record = adapter.record("https://github.com/example/sparse-routing").model_copy(
        update={"implementation_evidence": None}
    )

    verdict = adapter.verify_association(record)

    assert not verdict.verified
    assert verdict.reason == "no_implementation_evidence"
    assert verdict.missing == ("implementation_evidence",)


async def test_normalize_records_every_required_field() -> None:
    adapter = _adapter()

    normalized = await adapter.normalize(
        await adapter.fetch_metadata("https://github.com/example/sparse-routing")
    )

    assert normalized.fields["commit"] == "9f8e7d6c5b4a"
    assert normalized.fields["release_date"] == "2019-03-04"
    assert normalized.fields["license"] == "MIT"
    assert normalized.fields["dependency_lock"] == {
        "file": "uv.lock",
        "sha256": "5d41402abc4b2a76b9719d911017c592aabbccddeeff00112233445566778899",
    }
    assert normalized.fields["model_versions"] == {"router": "v2.1"}
    assert normalized.fields["dataset_versions"] == {"longdocs": "2019-01"}
    assert normalized.fields["claimed_association"] == "10.1234/abc"
    assert normalized.year == 2019


async def test_code_availability_requires_a_verified_association() -> None:
    adapter = _adapter()

    verified = await adapter.normalize(
        await adapter.fetch_metadata("https://github.com/example/sparse-routing")
    )
    unverified = await adapter.normalize(
        await adapter.fetch_metadata("https://github.com/example/unrelated")
    )

    assert verified.fields["code_available"] is True
    assert unverified.fields["code_available"] is False


async def test_version_resolution_is_exact() -> None:
    adapter = _adapter()

    raw = await adapter.fetch_version("https://github.com/example/sparse-routing", "9f8e7d6c5b4a")
    assert raw.revision == "9f8e7d6c5b4a"

    with pytest.raises(VersionUnavailableError):
        await adapter.fetch_version("https://github.com/example/sparse-routing", "deadbeef")


def test_release_date_is_parsed_as_a_date() -> None:
    record = _adapter().record("https://github.com/example/sparse-routing")

    assert record.release_date == date(2019, 3, 4)
