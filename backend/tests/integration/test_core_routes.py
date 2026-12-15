"""Core routes: sealed snapshot manifests and the audit view."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from httpx import AsyncClient

from app.domain.types import Claim, Version, Work, utc_now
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
    make_version: Callable[..., Version],
) -> None:
    work = await store.works.create(make_work())
    permitted = await store.versions.create(
        make_version(work.id, public_time=datetime(2024, 1, 1, tzinfo=UTC))
    )
    after_cutoff = await store.versions.create(
        make_version(work.id, public_time=datetime(2030, 1, 1, tzinfo=UTC))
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
    assert coverage["included"] >= 2
    assert coverage["by_type"]["versions"] >= 1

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
