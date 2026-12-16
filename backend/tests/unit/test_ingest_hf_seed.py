from __future__ import annotations

from pathlib import Path

import pytest

from app.domain.types import DecisionCategory
from app.ingest.hf_seed import HuggingFaceSeedAdapter
from app.ingest.retry import (
    ManifestMismatchError,
    PermissionDeniedError,
    SourceIntegrityError,
    VersionUnavailableError,
)

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "corpus" / "hf_seed"


def _adapter(root: Path = FIXTURE_ROOT) -> HuggingFaceSeedAdapter:
    return HuggingFaceSeedAdapter(root)


async def test_discover_reads_manifest_first_and_paginates() -> None:
    adapter = _adapter()

    first = await adapter.discover()

    assert first.upstream_revision == "9f2c0a1d4e"
    assert first.external_ids == ("paper-1001", "paper-1002")
    assert first.next_cursor == "2"
    assert adapter.checkpoint().cursor == "2"

    second = await adapter.discover(first.next_cursor)

    assert second.external_ids == ("paper-1003", "paper-1004")
    assert second.next_cursor is None
    assert adapter.checkpoint().cursor is None


async def test_checkpoint_resumes_from_last_committed_cursor() -> None:
    adapter = _adapter()
    await adapter.discover()
    adapter.checkpoint()

    resumed = _adapter_with_same_store(adapter)

    page = await resumed.discover()

    assert page.external_ids == ("paper-1003", "paper-1004")


def _adapter_with_same_store(adapter: HuggingFaceSeedAdapter) -> HuggingFaceSeedAdapter:
    return HuggingFaceSeedAdapter(FIXTURE_ROOT, checkpoints=adapter.checkpoints)


async def test_discover_detects_manifest_count_mismatch(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    card = root / "dataset_card.json"
    card.write_text(card.read_text().replace('"record_count": 5', '"record_count": 6'))
    adapter = _adapter(root)

    with pytest.raises(ManifestMismatchError):
        await adapter.discover()


async def test_discover_detects_manifest_forum_mismatch(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    card = root / "dataset_card.json"
    card.write_text(card.read_text().replace('"unique_forum_ids": 4', '"unique_forum_ids": 5'))

    with pytest.raises(ManifestMismatchError):
        await _adapter(root).discover()


async def test_file_hash_is_verified_before_parsing(tmp_path: Path) -> None:
    root = _copy_fixture(tmp_path)
    (root / "reviews_0002.jsonl").write_text("{not json at all")

    with pytest.raises(SourceIntegrityError):
        await _adapter(root).discover()


async def test_fetch_metadata_and_version_are_pinned() -> None:
    adapter = _adapter()

    metadata = await adapter.fetch_metadata("paper-1001")
    version = await adapter.fetch_version("paper-1001", "9f2c0a1d4e")

    assert metadata.revision == "9f2c0a1d4e"
    assert b"Sparse routing" in metadata.payload
    assert version.external_id == "paper-1001"


async def test_unknown_revision_is_unavailable_not_substituted() -> None:
    adapter = _adapter()

    with pytest.raises(VersionUnavailableError):
        await adapter.fetch_version("paper-1001", "other-revision")


async def test_normalize_produces_one_shape() -> None:
    adapter = _adapter()
    raw = await adapter.fetch_metadata("paper-1003")

    record = await adapter.normalize(raw)

    assert record.source == "hf_seed"
    assert record.external_id == "paper-1003"
    assert record.title == "A theory of warm-started optimization"
    assert record.authors == ("D. Novak",)
    assert record.year == 2020
    assert record.decision == "Accept (Poster)"
    assert record.normalized_decision is DecisionCategory.ACCEPTANCE
    assert record.label_source.value == "dataset_reported"
    assert record.forum == "paper-1003"


async def test_code_downloads_are_deferred_until_selection() -> None:
    adapter = _adapter()

    assert adapter.pending_code_downloads() == ("paper-1001", "paper-1002")
    with pytest.raises(PermissionDeniedError):
        await adapter.fetch_code("paper-1001")

    adapter.select(("paper-1001",))

    assert adapter.pending_code_downloads() == ("paper-1002",)
    raw = await adapter.fetch_code("paper-1001")
    assert raw.url == "https://huggingface.co/datasets/Vidushee/iclr-rejected-papers-with-code-1k/resolve/9f2c0a1d4e/code/paper-1001.zip"


def _copy_fixture(tmp_path: Path) -> Path:
    import shutil

    root = tmp_path / "hf_seed"
    shutil.copytree(FIXTURE_ROOT, root)
    return root
