"""Core routes: sealed snapshot manifests and the audit view."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.domain.types import (
    Claim,
    RightsDecision,
    RightsUse,
    SourceVersionState,
    Work,
    utc_now,
)
from app.store.postgres import PostgresStore

HEADERS = {"X-Actor": "curator-1", "X-Role": "curator", "Idempotency-Key": "snapshot-key-1"}


def snapshots_url(project_id: uuid.UUID) -> str:
    return f"/v1/projects/{project_id}/snapshots"


def audit_url(project_id: uuid.UUID, entity_id: uuid.UUID) -> str:
    return f"/v1/projects/{project_id}/audit/{entity_id}"


async def test_create_snapshot_seals_manifest_covering_permitted_records(
    client: AsyncClient,
    store: PostgresStore,
    project_id: uuid.UUID,
    make_work: Callable[..., Work],
    make_version_with_rights: Callable[..., Any],
) -> None:
    work = await store.works.create(make_work())
    permitted = await make_version_with_rights(
        work.id, public_time=datetime(2024, 1, 1, tzinfo=UTC)
    )
    after_cutoff = await make_version_with_rights(
        work.id, public_time=datetime(2030, 1, 1, tzinfo=UTC)
    )
    cutoff = datetime.now(UTC) + timedelta(hours=1)

    response = await client.post(
        snapshots_url(project_id),
        headers=HEADERS,
        json={
            "mode": "historical_replay",
            "cutoff": cutoff.isoformat(),
            "filters": {},
            "rights_version": "rights-v1",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert len(body["manifest_digest"]) == 64
    assert body["sealed_at"] is not None
    coverage = body["coverage"]
    assert coverage["excluded_post_cutoff"] == 1
    assert coverage["included"] == 2
    assert coverage["by_type"] == {"works": 1, "versions": 1}

    snapshot = await store.snapshots.get(project_id, uuid.UUID(body["snapshot_id"]))
    assert snapshot is not None
    assert snapshot.sealed_at is not None
    assert snapshot.manifest_digest == body["manifest_digest"]
    assert permitted.id in snapshot.permitted_record_ids
    assert after_cutoff.id not in snapshot.permitted_record_ids
    assert snapshot.cutoff == cutoff


async def test_replay_snapshot_requires_cutoff(client: AsyncClient, project_id: uuid.UUID) -> None:
    response = await client.post(
        snapshots_url(project_id),
        headers=HEADERS,
        json={"mode": "historical_replay", "cutoff": None},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "cutoff_required"


async def test_idempotent_replay_returns_the_stored_response(
    client: AsyncClient, store: PostgresStore, project_id: uuid.UUID
) -> None:
    body = {"mode": "live_discovery", "cutoff": None, "filters": {}, "rights_version": "rights-v1"}
    first = await client.post(snapshots_url(project_id), headers=HEADERS, json=body)
    second = await client.post(snapshots_url(project_id), headers=HEADERS, json=body)

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json() == second.json()
    items, _ = await store.snapshots.list(project_id)
    assert len(items) == 1


async def test_idempotency_key_reuse_with_different_request_is_conflict(
    client: AsyncClient, store: PostgresStore, project_id: uuid.UUID
) -> None:
    first = await client.post(
        snapshots_url(project_id),
        headers=HEADERS,
        json={"mode": "live_discovery", "cutoff": None},
    )
    assert first.status_code == 201

    second = await client.post(
        snapshots_url(project_id),
        headers=HEADERS,
        json={"mode": "live_discovery", "cutoff": "2020-01-01T00:00:00Z"},
    )
    assert second.status_code == 409
    assert second.json()["code"] == "idempotency_conflict"
    items, _ = await store.snapshots.list(project_id)
    assert len(items) == 1


async def test_mutation_requires_idempotency_key(client: AsyncClient, project_id: uuid.UUID) -> None:
    response = await client.post(
        snapshots_url(project_id),
        headers={"X-Actor": "curator-1", "X-Role": "curator"},
        json={"mode": "live_discovery"},
    )
    assert response.status_code == 403
    assert response.json()["code"] == "missing_idempotency_key"


async def test_snapshot_filters_restrict_the_manifest(
    client: AsyncClient,
    store: PostgresStore,
    project_id: uuid.UUID,
    make_work: Callable[..., Work],
    make_claim: Callable[..., Claim],
) -> None:
    work = await store.works.create(make_work())
    await store.claims.create(make_claim(uuid.uuid4()))

    response = await client.post(
        snapshots_url(project_id),
        headers=HEADERS,
        json={"mode": "live_discovery", "filters": {"entity_types": ["works"]}},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["coverage"]["by_type"] == {"works": 1}
    snapshot = await store.snapshots.get(project_id, uuid.UUID(body["snapshot_id"]))
    assert snapshot is not None
    assert snapshot.permitted_record_ids == (work.id,)


async def test_unknown_filter_is_rejected(client: AsyncClient, project_id: uuid.UUID) -> None:
    response = await client.post(
        snapshots_url(project_id),
        headers=HEADERS,
        json={"mode": "live_discovery", "filters": {"colour": "blue"}},
    )
    assert response.status_code == 422
    assert response.json()["code"] == "unsupported_filter"


async def test_audit_is_role_checked(client: AsyncClient, project_id: uuid.UUID) -> None:
    denied = await client.get(
        audit_url(project_id, uuid.uuid4()),
        headers={"X-Actor": "reader-1", "X-Role": "reader"},
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "role_denied"

    missing = await client.get(
        audit_url(project_id, uuid.uuid4()), headers={"X-Actor": "reader-1"}
    )
    assert missing.status_code == 403
    assert missing.json()["code"] == "missing_role"


async def test_audit_returns_events_for_entity(
    client: AsyncClient,
    store: PostgresStore,
    project_id: uuid.UUID,
    make_work: Callable[..., Work],
) -> None:
    work = await store.works.create(make_work())
    await store.works.update(
        work.model_copy(update={"revision": 2, "topic": "changed", "updated_at": utc_now()}), 1
    )

    response = await client.get(
        audit_url(project_id, work.id),
        headers={"X-Actor": "curator-1", "X-Role": "curator"},
    )
    assert response.status_code == 200
    events = response.json()["events"]
    assert len(events) == 1
    assert events[0]["entity_id"] == str(work.id)
    assert events[0]["prior_revision"] == 1
    assert events[0]["operation"] == "update"


async def test_concurrent_same_key_requests_seal_one_snapshot(
    client: AsyncClient, store: PostgresStore, project_id: uuid.UUID
) -> None:
    body = {"mode": "live_discovery", "cutoff": None, "filters": {}, "rights_version": "rights-v1"}
    first, second = await asyncio.gather(
        client.post(snapshots_url(project_id), headers=HEADERS, json=body),
        client.post(snapshots_url(project_id), headers=HEADERS, json=body),
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json() == second.json()
    items, _ = await store.snapshots.list(project_id)
    assert len(items) == 1


async def test_idempotency_key_is_scoped_to_the_project(
    client: AsyncClient, store: PostgresStore, project_id: uuid.UUID
) -> None:
    other_project = uuid.uuid4()
    body = {"mode": "live_discovery", "cutoff": None, "filters": {}, "rights_version": "rights-v1"}

    first = await client.post(snapshots_url(project_id), headers=HEADERS, json=body)
    second = await client.post(snapshots_url(other_project), headers=HEADERS, json=body)

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json()["snapshot_id"] != second.json()["snapshot_id"]
    items, _ = await store.snapshots.list(other_project)
    assert len(items) == 1
    assert items[0].project_id == other_project


async def test_same_instant_with_different_offset_replays(
    client: AsyncClient, store: PostgresStore, project_id: uuid.UUID
) -> None:
    first = await client.post(
        snapshots_url(project_id),
        headers=HEADERS,
        json={"mode": "historical_replay", "cutoff": "2025-01-01T00:00:00Z"},
    )
    second = await client.post(
        snapshots_url(project_id),
        headers=HEADERS,
        json={"mode": "historical_replay", "cutoff": "2025-01-01T01:00:00+01:00"},
    )

    assert first.status_code == 201
    assert second.status_code == 201
    assert first.json() == second.json()
    items, _ = await store.snapshots.list(project_id)
    assert len(items) == 1


async def test_failed_seal_rolls_back_snapshot_and_idempotency(
    client: AsyncClient,
    store: PostgresStore,
    project_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def boom(session: Any, record: Any) -> None:
        raise RuntimeError("snapshot write failed")

    monkeypatch.setattr(store.snapshots, "create_in_session", boom)
    with pytest.raises(RuntimeError):
        await client.post(
            snapshots_url(project_id),
            headers=HEADERS,
            json={"mode": "live_discovery"},
        )

    assert await store.idempotency.get(project_id, HEADERS["Idempotency-Key"]) is None
    items, _ = await store.snapshots.list(project_id)
    assert items == []

    monkeypatch.undo()
    retry = await client.post(
        snapshots_url(project_id), headers=HEADERS, json={"mode": "live_discovery"}
    )
    assert retry.status_code == 201


async def test_quarantined_version_never_enters_a_sealed_manifest(
    client: AsyncClient,
    store: PostgresStore,
    project_id: uuid.UUID,
    make_work: Callable[..., Work],
    make_version_with_rights: Callable[..., Any],
) -> None:
    work = await store.works.create(make_work())
    quarantined = await make_version_with_rights(
        work.id, state=SourceVersionState.QUARANTINED
    )

    response = await client.post(
        snapshots_url(project_id), headers=HEADERS, json={"mode": "live_discovery"}
    )

    assert response.status_code == 201
    body = response.json()
    assert body["coverage"]["excluded_ineligible_state"] == 1
    snapshot = await store.snapshots.get(project_id, uuid.UUID(body["snapshot_id"]))
    assert snapshot is not None
    assert quarantined.id not in snapshot.permitted_record_ids
    assert str(quarantined.id) not in snapshot.record_hashes


async def test_denied_and_unknown_rights_uses_are_excluded_with_a_reason(
    client: AsyncClient,
    store: PostgresStore,
    project_id: uuid.UUID,
    make_work: Callable[..., Work],
    make_version_with_rights: Callable[..., Any],
) -> None:
    work = await store.works.create(make_work())
    denied = await make_version_with_rights(
        work.id, decisions={RightsUse.MODEL_PROCESSING: RightsDecision.DENIED}
    )
    unknown = await make_version_with_rights(work.id, with_rights=False)

    response = await client.post(
        snapshots_url(project_id), headers=HEADERS, json={"mode": "live_discovery"}
    )

    assert response.status_code == 201
    body = response.json()
    assert body["coverage"]["excluded_rights"] == {
        "metadata_indexing:unknown": 1,
        "model_processing:denied": 1,
    }
    snapshot = await store.snapshots.get(project_id, uuid.UUID(body["snapshot_id"]))
    assert snapshot is not None
    assert denied.id not in snapshot.permitted_record_ids
    assert unknown.id not in snapshot.permitted_record_ids


async def test_snapshot_audit_event_carries_the_trace_correlation(
    client: AsyncClient, store: PostgresStore, project_id: uuid.UUID
) -> None:
    trace_id = uuid.uuid4()
    response = await client.post(
        snapshots_url(project_id),
        headers={**HEADERS, "X-Trace-Id": str(trace_id)},
        json={"mode": "live_discovery"},
    )

    assert response.status_code == 201
    snapshot_id = uuid.UUID(response.json()["snapshot_id"])
    events = await store.audit.list_for(project_id, snapshot_id)
    assert [event.operation for event in events] == ["snapshot.sealed"]
    assert events[0].correlation_id == trace_id


def test_runtime_env_parsing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from app.runtime import artifact_dir_from_env, database_url_from_env

    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://user:pass@db:5432/other")
    monkeypatch.setenv("SL_ARTIFACT_DIR", str(tmp_path / "blobs"))
    assert database_url_from_env() == "postgresql+asyncpg://user:pass@db:5432/other"
    assert artifact_dir_from_env() == tmp_path / "blobs"


def test_runtime_env_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.runtime import (
        DEFAULT_ARTIFACT_DIR,
        DEFAULT_DATABASE_URL,
        artifact_dir_from_env,
        database_url_from_env,
    )

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("SL_ARTIFACT_DIR", raising=False)
    assert database_url_from_env() == DEFAULT_DATABASE_URL
    assert artifact_dir_from_env() == DEFAULT_ARTIFACT_DIR


async def test_wired_app_serves_health(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from app.main import create_app
    from app.runtime import lifespan

    monkeypatch.setenv("SL_ARTIFACT_DIR", str(tmp_path / "blobs"))
    app = create_app()
    app.router.lifespan_context = lifespan
    async with app.router.lifespan_context(app):
        assert app.state.store is not None
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as wired:
            response = await wired.get("/v1/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok"}


async def test_build_store_from_env_uses_the_artifact_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.runtime import build_store_from_env

    monkeypatch.setenv("SL_ARTIFACT_DIR", str(tmp_path / "blobs"))
    store = build_store_from_env()
    try:
        ref = await store.artifacts.put(b"payload", "text/plain")
        assert (tmp_path / "blobs").exists()
        assert await store.artifacts.get(ref) == b"payload"
    finally:
        await store.dispose()


async def test_ingested_version_rights_resolve_when_sealing(
    client: AsyncClient, store: PostgresStore, project_id: uuid.UUID
) -> None:
    from app.ingest.corpus import FixtureCorpus

    corpus = FixtureCorpus(Path(__file__).resolve().parents[1] / "fixtures" / "corpus")
    entry = corpus.entry("openalex")
    imported = await client.post(
        f"/v1/projects/{project_id}/imports",
        headers={**HEADERS, "Idempotency-Key": "import-openalex"},
        json={
            "source": "openalex",
            "revision": entry.revision,
            "manifest_digest": corpus.manifest_digest("openalex"),
            "policy": "metadata-only",
        },
    )
    assert imported.status_code == 202

    versions, _ = await store.versions.list(project_id)
    imported_versions = [version for version in versions if version.source == "openalex"]
    assert imported_versions

    sealed = await client.post(
        snapshots_url(project_id),
        headers={**HEADERS, "Idempotency-Key": "seal-openalex"},
        json={"mode": "live_discovery", "filters": {"entity_types": ["versions"]}},
    )
    assert sealed.status_code == 201
    assert sealed.json()["coverage"]["excluded_rights"] == {}
    snapshot = await store.snapshots.get(project_id, uuid.UUID(sealed.json()["snapshot_id"]))
    assert snapshot is not None
    for version in imported_versions:
        assert version.id in snapshot.permitted_record_ids


async def test_claims_of_an_excluded_version_are_not_sealed(
    client: AsyncClient,
    store: PostgresStore,
    project_id: uuid.UUID,
    make_work: Callable[..., Work],
    make_version_with_rights: Callable[..., Any],
    make_claim: Callable[..., Claim],
) -> None:
    work = await store.works.create(make_work())
    quarantined = await make_version_with_rights(
        work.id, state=SourceVersionState.QUARANTINED
    )
    claim = await store.claims.create(make_claim(quarantined.id))

    response = await client.post(
        snapshots_url(project_id),
        headers=HEADERS,
        json={"mode": "live_discovery", "filters": {"entity_types": ["claims"]}},
    )

    assert response.status_code == 201
    body = response.json()
    assert body["coverage"]["excluded_version_blocked"] == 1
    snapshot = await store.snapshots.get(project_id, uuid.UUID(body["snapshot_id"]))
    assert snapshot is not None
    assert claim.id not in snapshot.permitted_record_ids


async def test_claims_of_a_permitted_version_are_sealed(
    client: AsyncClient,
    store: PostgresStore,
    project_id: uuid.UUID,
    make_work: Callable[..., Work],
    make_version_with_rights: Callable[..., Any],
    make_claim: Callable[..., Claim],
) -> None:
    work = await store.works.create(make_work())
    permitted = await make_version_with_rights(work.id)
    claim = await store.claims.create(make_claim(permitted.id))

    response = await client.post(
        snapshots_url(project_id),
        headers=HEADERS,
        json={"mode": "live_discovery", "filters": {"entity_types": ["claims"]}},
    )

    assert response.status_code == 201
    snapshot = await store.snapshots.get(project_id, uuid.UUID(response.json()["snapshot_id"]))
    assert snapshot is not None
    assert claim.id in snapshot.permitted_record_ids
