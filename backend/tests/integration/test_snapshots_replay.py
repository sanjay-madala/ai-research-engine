"""Snapshot sealing and the replay guard (spec §2.1, AT-06)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import pytest

from app.domain.errors import Conflict
from app.domain.types import (
    EvidenceSpan,
    Mode,
    Provenance,
    Snapshot,
    Version,
    Work,
    utc_now,
)
from app.store.postgres import PostgresStore
from app.store.replay_guard import (
    ReplayViolation,
    assert_permitted,
    manifest_digest,
    record_hash,
)

CUTOFF = datetime(2025, 1, 1, tzinfo=UTC)
BEFORE = datetime(2024, 6, 1, tzinfo=UTC)
AFTER = datetime(2025, 6, 1, tzinfo=UTC)


def build_snapshot(
    project_id: uuid.UUID,
    records: list[Any],
    *,
    cutoff: datetime | None = CUTOFF,
    sealed: bool = True,
    mode: Mode = Mode.HISTORICAL_REPLAY,
    hashes: dict[str, str] | None = None,
) -> Snapshot:
    record_hashes = hashes if hashes is not None else {str(record.id): record_hash(record) for record in records}
    digest = manifest_digest(
        mode=mode,
        cutoff=cutoff,
        policy_version="rights:rights-v1",
        index_version="index-v1",
        record_hashes=record_hashes,
    )
    return Snapshot(
        project_id=project_id,
        actor="test-actor",
        provenance=Provenance(source="integration-test"),
        mode=mode,
        permitted_record_ids=tuple(record.id for record in records),
        record_hashes=record_hashes,
        cutoff=cutoff,
        policy_version="rights:rights-v1",
        index_version="index-v1",
        manifest_digest=digest,
        sealed_at=utc_now() if sealed else None,
    )


def test_permitted_record_before_cutoff_passes(
    project_id: uuid.UUID, make_span: Callable[..., EvidenceSpan]
) -> None:
    span = make_span(uuid.uuid4(), created_at=BEFORE, updated_at=BEFORE)
    snapshot = build_snapshot(project_id, [span])
    assert_permitted(snapshot, span)


def test_post_cutoff_span_is_rejected(
    project_id: uuid.UUID, make_span: Callable[..., EvidenceSpan]
) -> None:
    span = make_span(uuid.uuid4(), created_at=AFTER, updated_at=AFTER)
    snapshot = build_snapshot(project_id, [span])
    with pytest.raises(ReplayViolation) as excinfo:
        assert_permitted(snapshot, span)
    assert excinfo.value.code == "record_after_cutoff"


def test_unlisted_record_is_rejected(
    project_id: uuid.UUID, make_span: Callable[..., EvidenceSpan]
) -> None:
    permitted = make_span(uuid.uuid4(), created_at=BEFORE, updated_at=BEFORE)
    other = make_span(uuid.uuid4(), created_at=BEFORE, updated_at=BEFORE)
    snapshot = build_snapshot(project_id, [permitted])
    with pytest.raises(ReplayViolation) as excinfo:
        assert_permitted(snapshot, other)
    assert excinfo.value.code == "record_not_permitted"


def test_unsealed_snapshot_is_rejected(
    project_id: uuid.UUID, make_span: Callable[..., EvidenceSpan]
) -> None:
    span = make_span(uuid.uuid4(), created_at=BEFORE, updated_at=BEFORE)
    snapshot = build_snapshot(project_id, [span], sealed=False)
    with pytest.raises(ReplayViolation) as excinfo:
        assert_permitted(snapshot, span)
    assert excinfo.value.code == "snapshot_unsealed"


def test_version_without_public_time_is_unavailable(
    project_id: uuid.UUID, make_work: Callable[..., Work], make_version: Callable[..., Version]
) -> None:
    work = make_work()
    version = make_version(work.id, public_time=None)
    snapshot = build_snapshot(project_id, [version])
    with pytest.raises(ReplayViolation) as excinfo:
        assert_permitted(snapshot, version)
    assert excinfo.value.code == "record_time_unavailable"


def test_version_public_time_after_cutoff_is_rejected(
    project_id: uuid.UUID, make_work: Callable[..., Work], make_version: Callable[..., Version]
) -> None:
    work = make_work()
    version = make_version(work.id, public_time=AFTER)
    snapshot = build_snapshot(project_id, [version])
    with pytest.raises(ReplayViolation) as excinfo:
        assert_permitted(snapshot, version)
    assert excinfo.value.code == "record_after_cutoff"


def test_hash_mismatch_is_rejected(
    project_id: uuid.UUID, make_span: Callable[..., EvidenceSpan]
) -> None:
    span = make_span(uuid.uuid4(), created_at=BEFORE, updated_at=BEFORE)
    snapshot = build_snapshot(project_id, [span], hashes={str(span.id): "0" * 64})
    with pytest.raises(ReplayViolation) as excinfo:
        assert_permitted(snapshot, span)
    assert excinfo.value.code == "record_hash_mismatch"


async def test_sealed_snapshot_is_immutable(store: PostgresStore, project_id: uuid.UUID) -> None:
    snapshot = build_snapshot(project_id, [])
    await store.snapshots.create(snapshot)
    with pytest.raises(Conflict) as excinfo:
        await store.snapshots.update(
            snapshot.model_copy(
                update={"revision": 2, "policy_version": "changed", "updated_at": utc_now()}
            ),
            1,
        )
    assert excinfo.value.code == "snapshot_sealed"


async def test_unsealed_snapshot_can_be_sealed(store: PostgresStore, project_id: uuid.UUID) -> None:
    snapshot = build_snapshot(project_id, [], sealed=False)
    await store.snapshots.create(snapshot)
    sealed = await store.snapshots.update(
        snapshot.model_copy(update={"revision": 2, "sealed_at": utc_now(), "updated_at": utc_now()}),
        1,
    )
    assert sealed.sealed_at is not None


def test_missing_hash_entry_fails_closed(
    project_id: uuid.UUID, make_span: Callable[..., EvidenceSpan]
) -> None:
    span = make_span(uuid.uuid4(), created_at=BEFORE, updated_at=BEFORE)
    snapshot = build_snapshot(project_id, [span], hashes={})
    with pytest.raises(ReplayViolation) as excinfo:
        assert_permitted(snapshot, span)
    assert excinfo.value.code == "record_hash_missing"
