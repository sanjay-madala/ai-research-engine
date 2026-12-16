from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from app.domain.types import RightsDecision, RightsUse
from app.ingest.hf_seed import HuggingFaceSeedAdapter
from app.ingest.http import LiveSourceSettings
from app.ingest.http import PermissionDenied as HttpPermissionDenied
from app.ingest.http_client import HttpxFetcher
from app.ingest.retry import ManifestMismatchError, SourceIntegrityError
from app.ingest.rights_matrix import RightsMatrix

SEED_URL = "https://huggingface.co/datasets/example/seed/resolve/9f2c0a1d4e"
CHECKED = datetime(2026, 12, 16, tzinfo=UTC)


def _line(forum_id: str, review_id: str, title: str, decision: str = "Reject") -> str:
    return json.dumps(
        {
            "forum_id": forum_id,
            "review_id": review_id,
            "title": title,
            "authors": ["A. Chen"],
            "year": 2020,
            "domain": "ml",
            "decision": decision,
            "rating": 3,
            "summary": "a summary",
        }
    )


REVIEWS_1 = ("\n".join([_line("paper-1001", "r1", "First paper"), _line("paper-1002", "r2", "Second paper")]) + "\n").encode()
REVIEWS_2 = (_line("paper-1001", "r3", "First paper") + "\n").encode()

CARD: dict[str, Any] = {
    "dataset": "example/seed",
    "revision": "9f2c0a1d4e",
    "unique_forum_ids": 2,
    "record_count": 3,
    "files": [
        {
            "path": "reviews_0001.jsonl",
            "sha256": hashlib.sha256(REVIEWS_1).hexdigest(),
            "records": 2,
        },
        {
            "path": "reviews_0002.jsonl",
            "sha256": hashlib.sha256(REVIEWS_2).hexdigest(),
            "records": 1,
        },
    ],
    "code_files": [{"forum_id": "paper-1001", "path": "code/paper-1001.zip"}],
}


def _adapter(**kwargs: object) -> HuggingFaceSeedAdapter:
    settings = LiveSourceSettings()
    fetcher = HttpxFetcher(settings, sleep=lambda _: None)
    return HuggingFaceSeedAdapter(
        None, fetcher=fetcher, settings=settings, seed_url=SEED_URL, **kwargs
    )  # type: ignore[arg-type]


def _mock_seed() -> None:
    respx.get(f"{SEED_URL}/dataset_card.json").mock(return_value=httpx.Response(200, json=CARD))
    respx.get(f"{SEED_URL}/reviews_0001.jsonl").mock(
        return_value=httpx.Response(200, content=REVIEWS_1)
    )
    respx.get(f"{SEED_URL}/reviews_0002.jsonl").mock(
        return_value=httpx.Response(200, content=REVIEWS_2)
    )


@respx.mock
async def test_live_discover_reads_the_manifest_before_the_jsonl() -> None:
    _mock_seed()
    adapter = _adapter()

    page = await adapter.discover()

    requested = [str(call.request.url) for call in respx.calls]
    assert requested[0] == f"{SEED_URL}/dataset_card.json"
    assert page.upstream_revision == "9f2c0a1d4e"
    assert page.external_ids == ("paper-1001", "paper-1002")


@respx.mock
async def test_live_hash_is_verified_before_parsing() -> None:
    respx.get(f"{SEED_URL}/dataset_card.json").mock(return_value=httpx.Response(200, json=CARD))
    respx.get(f"{SEED_URL}/reviews_0001.jsonl").mock(
        return_value=httpx.Response(200, content=b"{not json at all")
    )
    respx.get(f"{SEED_URL}/reviews_0002.jsonl").mock(
        return_value=httpx.Response(200, content=REVIEWS_2)
    )

    with pytest.raises(SourceIntegrityError):
        await _adapter().discover()


@respx.mock
async def test_live_fetch_metadata_and_normalize() -> None:
    _mock_seed()
    adapter = _adapter()

    raw = await adapter.fetch_metadata("paper-1001")
    record = await adapter.normalize(raw)

    assert raw.url == f"{SEED_URL}/reviews_0001.jsonl"
    assert record.title == "First paper"
    assert record.forum == "paper-1001"
    assert record.decision == "Reject"
    assert record.fields["review_ids"] == ["r1", "r3"]


@respx.mock
async def test_live_429_on_the_manifest_is_retried() -> None:
    route = respx.get(f"{SEED_URL}/dataset_card.json").mock(
        side_effect=[httpx.Response(429), httpx.Response(200, json=CARD)]
    )
    respx.get(f"{SEED_URL}/reviews_0001.jsonl").mock(
        return_value=httpx.Response(200, content=REVIEWS_1)
    )
    respx.get(f"{SEED_URL}/reviews_0002.jsonl").mock(
        return_value=httpx.Response(200, content=REVIEWS_2)
    )

    page = await _adapter().discover()

    assert route.call_count == 2
    assert page.external_ids == ("paper-1001", "paper-1002")


def test_live_mode_requires_a_seed_url() -> None:
    settings = LiveSourceSettings()

    with pytest.raises(ValueError):
        HuggingFaceSeedAdapter(None, fetcher=HttpxFetcher(settings), settings=settings)


@respx.mock
async def test_live_reads_record_per_file_rights() -> None:
    _mock_seed()
    matrix = RightsMatrix()
    settings = LiveSourceSettings()
    adapter = HuggingFaceSeedAdapter(
        None,
        fetcher=HttpxFetcher(settings, sleep=lambda _: None),
        settings=settings,
        seed_url=SEED_URL,
        rights=matrix,
        rights_checked_at=CHECKED,
    )

    await adapter.discover()

    records = matrix.records("reviews_0001.jsonl")
    decisions = {record.use: record.decision for record in records}
    assert decisions[RightsUse.METADATA_INDEXING] is RightsDecision.ALLOWED
    assert decisions[RightsUse.MODEL_PROCESSING] is RightsDecision.UNKNOWN
    assert "Hugging Face Hub terms of service" in records[0].basis
    assert "2026-12-16" in records[0].basis


@respx.mock
async def test_live_seed_url_must_be_pinned_to_the_manifest_revision() -> None:
    unpinned = "https://huggingface.co/datasets/example/seed/resolve/main"
    respx.get(f"{unpinned}/dataset_card.json").mock(
        return_value=httpx.Response(200, json=CARD)
    )
    settings = LiveSourceSettings()
    adapter = HuggingFaceSeedAdapter(
        None,
        fetcher=HttpxFetcher(settings, sleep=lambda _: None),
        settings=settings,
        seed_url=unpinned,
    )

    with pytest.raises(ManifestMismatchError):
        await adapter.discover()


async def test_deferred_code_download_raises_the_contract_permission_error() -> None:
    fixture_root = Path(__file__).resolve().parents[1] / "fixtures" / "corpus" / "hf_seed"
    adapter = HuggingFaceSeedAdapter(fixture_root)

    with pytest.raises(HttpPermissionDenied):
        await adapter.fetch_code("paper-1001")
