from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.routes import ingest_routes
from app.ingest.corpus import FixtureCorpus
from app.main import create_app
from tests.support.memory_store import InMemoryStore

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "corpus"
CORPUS = FixtureCorpus(FIXTURE_ROOT)
HF_DIGEST = CORPUS.manifest_digest("hf_seed")
HF_REVISION = CORPUS.entry("hf_seed").revision


@pytest.fixture
async def import_client(memory_store: InMemoryStore) -> AsyncIterator[AsyncClient]:
    app = create_app()
    app.state.store = memory_store
    app.state.corpus = FixtureCorpus(FIXTURE_ROOT)
    app.include_router(ingest_routes.router, prefix="/v1")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def _headers(key: str = "import-key-1", role: str = "curator") -> dict[str, str]:
    return {"X-Actor": "curator-1", "X-Role": role, "Idempotency-Key": key}


def _body(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "source": "hf_seed",
        "revision": HF_REVISION,
        "manifest_digest": HF_DIGEST,
        "policy": "metadata-only",
    }
    base.update(overrides)
    return base


async def test_import_returns_202_with_job_status_url_reservation_and_reconciliation(
    import_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )

    assert response.status_code == 202, response.text
    data = response.json()
    assert data["status"] == "accepted"
    assert data["status_url"] == f"/v1/projects/{project_id}/imports/{data['job_id']}"
    assert data["reserved_usd"] == 2.5
    reconciliation = data["reconciliation"]
    assert reconciliation["source"] == "hf_seed"
    assert reconciliation["policy"] == "metadata-only"
    assert reconciliation["intake"] == 4
    assert reconciliation["versions_created"] == 4
    assert reconciliation["versions_skipped"] == 0
    assert reconciliation["dispositions"]["peer_reviewed_rejection"] == 2
    assert reconciliation["dispositions"]["acceptance"] == 1
    assert reconciliation["dispositions"]["withdrawal"] == 1
    assert await memory_store.ledger.available(project_id) == 10_000.0 - 2.5

    versions, _ = await memory_store.versions.list(project_id)
    assert len(versions) == 4
    submissions, _ = await memory_store.submissions.list(project_id)
    assert len(submissions) == 4


async def test_import_is_idempotent_on_key(
    import_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    first = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )
    second = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )

    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] == second.json()["job_id"]
    assert await memory_store.ledger.available(project_id) == 10_000.0 - 2.5
    versions, _ = await memory_store.versions.list(project_id)
    assert len(versions) == 4


async def test_duplicate_import_with_new_key_creates_no_duplicate_versions(
    import_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers("key-1")
    )
    second = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers("key-2")
    )

    reconciliation = second.json()["reconciliation"]
    assert reconciliation["versions_created"] == 0
    assert reconciliation["versions_skipped"] == 4
    versions, _ = await memory_store.versions.list(project_id)
    assert len(versions) == 4
    works, _ = await memory_store.works.list(project_id)
    assert len(works) == 4


async def test_reusing_a_key_with_a_different_body_conflicts(
    import_client: AsyncClient, project_id: uuid.UUID
) -> None:
    await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers("shared")
    )
    response = await import_client.post(
        f"/v1/projects/{project_id}/imports",
        json=_body(source="manual"),
        headers=_headers("shared"),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "idempotency_conflict"


async def test_role_is_enforced(import_client: AsyncClient, project_id: uuid.UUID) -> None:
    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers(role="reader")
    )

    assert response.status_code == 403
    assert response.json()["code"] == "role_denied"


async def test_missing_idempotency_key_is_forbidden(
    import_client: AsyncClient, project_id: uuid.UUID
) -> None:
    response = await import_client.post(
        f"/v1/projects/{project_id}/imports",
        json=_body(),
        headers={"X-Actor": "curator-1", "X-Role": "curator"},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "missing_idempotency_key"


async def test_manifest_mismatch_is_rejected(
    import_client: AsyncClient, project_id: uuid.UUID
) -> None:
    response = await import_client.post(
        f"/v1/projects/{project_id}/imports",
        json=_body(manifest_digest="0" * 64),
        headers=_headers(),
    )

    assert response.status_code == 422
    assert response.json()["code"] == "manifest_mismatch"


async def test_revision_mismatch_is_rejected(
    import_client: AsyncClient, project_id: uuid.UUID
) -> None:
    response = await import_client.post(
        f"/v1/projects/{project_id}/imports",
        json=_body(revision="other-revision"),
        headers=_headers(),
    )

    assert response.status_code == 409
    assert response.json()["code"] == "revision_conflict"


async def test_unknown_source_is_rejected(
    import_client: AsyncClient, project_id: uuid.UUID
) -> None:
    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(source="scopus"), headers=_headers()
    )

    assert response.status_code == 422
    assert response.json()["code"] == "unknown_source"


async def test_status_url_resolves_to_the_job(
    import_client: AsyncClient, project_id: uuid.UUID
) -> None:
    created = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )
    status_url = created.json()["status_url"]

    response = await import_client.get(status_url, headers=_headers())

    assert response.status_code == 200
    assert response.json()["job_id"] == created.json()["job_id"]


async def test_unknown_job_is_404(import_client: AsyncClient, project_id: uuid.UUID) -> None:
    response = await import_client.get(
        f"/v1/projects/{project_id}/imports/{uuid.uuid4()}", headers=_headers()
    )

    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


async def test_versioned_source_imports_each_version(
    import_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    corpus = FixtureCorpus(FIXTURE_ROOT)
    body = _body(
        source="openreview",
        revision=corpus.entry("openreview").revision,
        manifest_digest=corpus.manifest_digest("openreview"),
    )

    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=body, headers=_headers()
    )

    assert response.status_code == 202, response.text
    reconciliation = response.json()["reconciliation"]
    assert reconciliation["intake"] == 3
    assert reconciliation["versions_created"] == 3
    versions, _ = await memory_store.versions.list(project_id)
    assert sorted(version.source_revision for version in versions) == [
        "1",
        "1510100000000",
        "1510150000000",
    ]
