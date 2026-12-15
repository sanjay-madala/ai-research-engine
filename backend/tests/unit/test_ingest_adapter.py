from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from app.domain.types import RightsDecision, RightsUse
from app.ingest.adapter import (
    Adapter,
    Checkpoint,
    InMemoryCheckpointStore,
    NormalizedRecord,
    RawRecord,
    ReplyLister,
)
from app.ingest.retry import SourceIntegrityError
from app.ingest.rights_matrix import RightsMatrix
from app.shared.rights import RightsRecord

NOW = datetime(2026, 12, 16, tzinfo=UTC)
PAYLOAD = b'{"id": "paper-1", "title": "A paper"}'


class FakeAdapter:
    source_id = "IN-99"
    source_name = "fake"
    adapter_version = "2.1.0"

    def __init__(self, store: InMemoryCheckpointStore, rights: RightsMatrix | None = None) -> None:
        self._checkpoints = store
        self._rights = rights
        self._cursor: str | None = None
        self._upstream_revision = "none"
        self._retrieved_at = NOW
        self._payload_digest = hashlib.sha256(b"").hexdigest()

    def _record(self, payload: bytes, revision: str, cursor: str | None) -> None:
        self._payload_digest = hashlib.sha256(payload).hexdigest()
        self._upstream_revision = revision
        self._cursor = cursor
        self._retrieved_at = NOW

    @property
    def retrieved_at(self) -> datetime:
        return self._retrieved_at

    async def discover(self, cursor: str | None = None) -> str:
        self._record(PAYLOAD, "rev-7", "cursor-2")
        return "discovered"

    async def fetch_metadata(self, external_id: str) -> RawRecord:
        return RawRecord(external_id=external_id, revision="rev-7", payload=PAYLOAD)

    async def fetch_version(self, external_id: str, revision: str) -> RawRecord:
        return RawRecord(external_id=external_id, revision=revision, payload=PAYLOAD)

    async def normalize(self, raw: RawRecord) -> NormalizedRecord:
        return NormalizedRecord(
            source=self.source_name, external_id=raw.external_id, revision=raw.revision
        )

    def checkpoint(self) -> Checkpoint:
        rights_status = (
            self._rights.status(self.source_name) if self._rights else RightsDecision.UNKNOWN
        )
        checkpoint = Checkpoint(
            adapter=self.source_name,
            source_id=self.source_id,
            cursor=self._cursor,
            upstream_revision=self._upstream_revision,
            retrieved_at=self._retrieved_at,
            payload_digest=self._payload_digest,
            rights_status=rights_status,
            adapter_version=self.adapter_version,
        )
        self._checkpoints.put(checkpoint)
        return checkpoint


class FakeReplyLister:
    async def list_replies(self, forum_id: str) -> list[RawRecord]:
        return [RawRecord(external_id=f"{forum_id}-r1", revision="v1", payload=PAYLOAD)]


def _rights_all_allowed(source: str) -> RightsMatrix:
    matrix = RightsMatrix()
    for use in RightsUse:
        matrix.record(
            source,
            RightsRecord(
                use=use,
                decision=RightsDecision.ALLOWED,
                basis="fixture licence",
                checked_at=NOW,
                responsible_role="curator",
            ),
        )
    return matrix


async def test_adapter_protocol_is_structural() -> None:
    adapter = FakeAdapter(InMemoryCheckpointStore())

    assert isinstance(adapter, Adapter)
    assert not isinstance(adapter, ReplyLister)


async def test_reply_lister_is_optional_protocol() -> None:
    assert isinstance(FakeReplyLister(), ReplyLister)


async def test_checkpoint_persists_cursor_revision_digest_rights_and_version() -> None:
    store = InMemoryCheckpointStore()
    adapter = FakeAdapter(store, _rights_all_allowed("fake"))

    await adapter.discover()
    checkpoint = adapter.checkpoint()

    assert store.get("fake") == checkpoint
    assert checkpoint.cursor == "cursor-2"
    assert checkpoint.upstream_revision == "rev-7"
    assert checkpoint.retrieved_at == NOW
    assert checkpoint.payload_digest == hashlib.sha256(PAYLOAD).hexdigest()
    assert checkpoint.rights_status is RightsDecision.ALLOWED
    assert checkpoint.adapter_version == "2.1.0"


async def test_checkpoint_resume_uses_last_committed_cursor() -> None:
    store = InMemoryCheckpointStore()
    first = FakeAdapter(store)
    await first.discover()
    first.checkpoint()

    assert store.get("fake") is not None
    assert store.get("fake").cursor == "cursor-2"  # type: ignore[union-attr]


def test_raw_record_digest_is_sha256_of_payload() -> None:
    raw = RawRecord(external_id="paper-1", revision="v1", payload=PAYLOAD)

    assert raw.payload_digest == hashlib.sha256(PAYLOAD).hexdigest()


def test_checkpoint_requires_hex_digest() -> None:
    with pytest.raises(ValueError):
        Checkpoint(
            adapter="fake",
            source_id="IN-99",
            cursor=None,
            upstream_revision="r1",
            retrieved_at=NOW,
            payload_digest="not-a-digest",
            rights_status=RightsDecision.UNKNOWN,
            adapter_version="1",
        )


def test_missing_version_is_a_source_error(tmp_path: Path) -> None:
    error = SourceIntegrityError("digest mismatch for reviews.jsonl")

    assert error.code == "source_integrity_error"
    assert not error.retryable
