from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from app.api.routes import ingest_routes
from app.domain.types import (
    DecisionCategory,
    RightsDecision,
    RightsUse,
    SourceVersionState,
)
from app.ingest.adapter import (
    Checkpoint,
    DiscoveryPage,
    InMemoryCheckpointStore,
    NormalizedRecord,
    RawRecord,
)
from app.ingest.corpus import FixtureCorpus
from app.ingest.coverage import benchmark_eligible
from app.ingest.retry import (
    PermissionDeniedError,
    TransientSourceError,
    VersionUnavailableError,
)
from app.main import create_app
from app.shared.rights import RightsRecord
from app.store.base import ArtifactRef
from tests.support.memory_store import InMemoryStore

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "corpus"
CORPUS = FixtureCorpus(FIXTURE_ROOT)
HF_DIGEST = CORPUS.manifest_digest("hf_seed")
HF_REVISION = CORPUS.entry("hf_seed").revision
NOW = datetime(2026, 12, 16, tzinfo=UTC)


def _body(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "source": "hf_seed",
        "revision": HF_REVISION,
        "manifest_digest": HF_DIGEST,
        "policy": "metadata-only",
    }
    base.update(overrides)
    return base


def _source_body(source: str, **overrides: object) -> dict[str, object]:
    return _body(
        source=source,
        revision=CORPUS.entry(source).revision,
        manifest_digest=CORPUS.manifest_digest(source),
        **overrides,
    )


def _headers(key: str = "import-key-1", role: str = "curator") -> dict[str, str]:
    return {"X-Actor": "curator-1", "X-Role": role, "Idempotency-Key": key}


def _allowed_rights() -> tuple[RightsRecord, ...]:
    return tuple(
        RightsRecord(
            use=use,
            decision=RightsDecision.ALLOWED,
            basis="test fixture",
            checked_at=NOW,
            responsible_role="curator",
        )
        for use in RightsUse
    )


class ScriptedAdapter:
    source_id = "IN-01"
    source_name = "hf_seed"
    adapter_version = "test-1.0"

    def __init__(
        self,
        *,
        failures: list[Exception | None] | None = None,
        ids: tuple[str, ...] = ("paper-1",),
        rights_records: tuple[RightsRecord, ...] | None = None,
        discover_error: Exception | None = None,
    ) -> None:
        self.failures = failures or []
        self.ids = ids
        self.rights_records = rights_records
        self.discover_error = discover_error
        self.fetch_calls = 0
        self._retrieved_at = NOW

    @property
    def retrieved_at(self) -> datetime:
        return self._retrieved_at

    def rights_for(self, artefact_id: str) -> tuple[RightsRecord, ...]:
        if self.rights_records is not None:
            return self.rights_records
        return _allowed_rights()

    async def discover(self, cursor: str | None = None) -> DiscoveryPage:
        if self.discover_error is not None:
            raise self.discover_error
        return DiscoveryPage(
            cursor=cursor,
            next_cursor=None,
            external_ids=self.ids,
            upstream_revision="fixture-rev",
            retrieved_at=self._retrieved_at,
            payload_digest="0" * 64,
        )

    async def fetch_metadata(self, external_id: str) -> RawRecord:
        failure = self.failures[self.fetch_calls] if self.fetch_calls < len(self.failures) else None
        self.fetch_calls += 1
        if failure is not None:
            raise failure
        return RawRecord(external_id=external_id, revision="v1", payload=b'{"title": "Scripted"}')

    async def fetch_version(self, external_id: str, revision: str) -> RawRecord:
        return await self.fetch_metadata(external_id)

    async def normalize(self, raw: RawRecord) -> NormalizedRecord:
        return NormalizedRecord(
            source=self.source_name,
            external_id=raw.external_id,
            revision=raw.revision,
            title="Scripted paper",
            year=2020,
            decision="Reject",
            normalized_decision=DecisionCategory.PEER_REVIEWED_REJECTION,
        )

    def checkpoint(self) -> Checkpoint:
        return Checkpoint(
            adapter=self.source_name,
            source_id=self.source_id,
            cursor=None,
            upstream_revision="fixture-rev",
            retrieved_at=self._retrieved_at,
            payload_digest="0" * 64,
            rights_status=RightsDecision.ALLOWED,
            adapter_version=self.adapter_version,
        )


class SleepRecorder:
    def __init__(self) -> None:
        self.delays: list[float] = []

    async def sleep(self, delay: float) -> None:
        self.delays.append(delay)


def _build_app(store: InMemoryStore) -> FastAPI:
    app = create_app()
    app.state.store = store
    app.state.corpus = FixtureCorpus(FIXTURE_ROOT)
    if not any(
        getattr(route, "path", "") == "/v1/projects/{project_id}/imports" for route in app.routes
    ):
        app.include_router(ingest_routes.router, prefix="/v1")
    return app


@pytest.fixture
def import_app(memory_store: InMemoryStore) -> FastAPI:
    return _build_app(memory_store)


@pytest.fixture
async def import_client(import_app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=import_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def lenient_client(import_app: FastAPI) -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=import_app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


def _script_adapter(
    monkeypatch: pytest.MonkeyPatch, import_app: FastAPI, adapter: ScriptedAdapter
) -> None:
    corpus: FixtureCorpus = import_app.state.corpus
    monkeypatch.setattr(corpus, "adapter_for", lambda source, **kwargs: adapter)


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
    assert reconciliation["metadata_persisted"] == 4
    assert reconciliation["dispositions"]["peer_reviewed_rejection"] == 2
    assert reconciliation["dispositions"]["acceptance"] == 1
    assert reconciliation["dispositions"]["withdrawal"] == 1
    assert reconciliation["rights"] == {"allowed": 4}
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


async def test_same_key_in_another_project_does_not_replay(
    import_client: AsyncClient, memory_store: InMemoryStore
) -> None:
    project_a, project_b = uuid.uuid4(), uuid.uuid4()

    first = await import_client.post(
        f"/v1/projects/{project_a}/imports", json=_body(), headers=_headers("shared-key")
    )
    second = await import_client.post(
        f"/v1/projects/{project_b}/imports", json=_body(), headers=_headers("shared-key")
    )

    assert first.status_code == second.status_code == 202
    assert first.json()["job_id"] != second.json()["job_id"]
    versions_a, _ = await memory_store.versions.list(project_a)
    versions_b, _ = await memory_store.versions.list(project_b)
    assert len(versions_a) == len(versions_b) == 4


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


async def test_tampered_corpus_is_rejected_even_with_the_recorded_digest(
    import_client: AsyncClient, import_app: FastAPI, project_id: uuid.UUID, tmp_path: Path
) -> None:
    import shutil

    corpus_root = tmp_path / "corpus"
    shutil.copytree(FIXTURE_ROOT, corpus_root)
    tampered = corpus_root / "hf_seed" / "reviews_0001.jsonl"
    tampered.write_text(tampered.read_text() + "\n")
    import_app.state.corpus = FixtureCorpus(corpus_root)

    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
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


async def test_versioned_source_imports_each_version_and_its_replies(
    import_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_source_body("openreview"), headers=_headers()
    )

    assert response.status_code == 202, response.text
    reconciliation = response.json()["reconciliation"]
    assert reconciliation["intake"] == 9
    assert reconciliation["versions_created"] == 9
    assert reconciliation["dispositions"]["peer_reviewed_rejection"] >= 2
    assert sum(reconciliation["dispositions"].values()) == reconciliation["intake"]
    versions, _ = await memory_store.versions.list(project_id)
    identities = sorted((version.external_id, version.source_revision) for version in versions)
    assert len(identities) == 9
    assert ("F1", "1510100000000") in identities
    assert ("F1", "1510150000000") in identities
    assert ("A1", "1510300000000") in identities
    assert ("D2", "1") in identities
    submissions, _ = await memory_store.submissions.list(project_id)
    original = {submission.original_decision for submission in submissions}
    assert "Reject (Poster)" in original
    assert "Reject" in original
    assert any(submission.year == 2024 for submission in submissions)
    works, _ = await memory_store.works.list(project_id)
    assert len(works) == 2


async def test_rights_unknown_blocks_one_artefact_and_permitted_work_continues(
    import_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_source_body("manual"), headers=_headers()
    )

    assert response.status_code == 202, response.text
    reconciliation = response.json()["reconciliation"]
    assert reconciliation["intake"] == 2
    assert reconciliation["versions_created"] == 1
    assert reconciliation["excluded"] == {"rights_denied:metadata_indexing": 1}
    assert reconciliation["rights"] == {"allowed": 1, "unknown": 1}
    versions, _ = await memory_store.versions.list(project_id)
    assert [version.external_id for version in versions] == ["10.5555/manual.1"]


async def test_artefact_without_rights_records_is_blocked(
    import_client: AsyncClient,
    import_app: FastAPI,
    memory_store: InMemoryStore,
    project_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _script_adapter(monkeypatch, import_app, ScriptedAdapter(rights_records=()))

    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )

    assert response.status_code == 202
    reconciliation = response.json()["reconciliation"]
    assert reconciliation["versions_created"] == 0
    assert reconciliation["rights"] == {"unknown": 1}
    assert reconciliation["excluded"] == {"rights_denied:metadata_indexing,local_storage": 1}
    versions, _ = await memory_store.versions.list(project_id)
    assert versions == []


async def test_normalized_metadata_and_rights_are_persisted(
    import_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )
    versions, _ = await memory_store.versions.list(project_id)
    version = versions[0]

    assert version.rights_id is not None
    events = await memory_store.audit.list_for(project_id, version.id)
    assert len(events) == 1
    event = events[0]
    assert event.operation == "corpus.imported"
    assert version.rights_id == event.id
    reason = json.loads(event.reason)
    assert reason["raw_digest"] == version.digest
    assert reason["rights_status"] == "allowed"

    stored = json.loads(
        await memory_store.artifacts.get(
            ArtifactRef(digest=reason["metadata_digest"], size=0, content_type="application/json")
        )
    )
    assert stored["normalized"]["source"] == "hf_seed"
    assert stored["adapter"]["source_id"] == "IN-01"
    decisions = {record["use"]: record["decision"] for record in stored["rights"]}
    assert decisions["metadata_indexing"] == "allowed"
    assert decisions["local_storage"] == "allowed"
    assert decisions["external_model_transfer"] == "denied"


async def test_unverified_manual_records_are_quarantined_and_isolated(
    import_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_source_body("manual"), headers=_headers("m")
    )
    await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers("h")
    )
    versions, _ = await memory_store.versions.list(project_id)

    states = sorted(version.state.value for version in versions)
    assert states == [
        SourceVersionState.QUARANTINED.value,
        SourceVersionState.VERIFIED.value,
        SourceVersionState.VERIFIED.value,
        SourceVersionState.VERIFIED.value,
        SourceVersionState.VERIFIED.value,
    ]
    eligible = benchmark_eligible(versions)
    assert len(eligible) == 4
    assert all(version.state is SourceVersionState.VERIFIED for version in eligible)


async def test_transient_fetch_failure_is_retried_then_succeeds(
    import_client: AsyncClient,
    import_app: FastAPI,
    project_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = SleepRecorder()
    import_app.state.sleep = recorder.sleep
    adapter = ScriptedAdapter(
        failures=[TransientSourceError("timeout"), TransientSourceError("timeout")]
    )
    _script_adapter(monkeypatch, import_app, adapter)

    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )

    assert response.status_code == 202, response.text
    assert adapter.fetch_calls == 3
    assert recorder.delays == [0.5, 1.0]
    assert response.json()["reconciliation"]["versions_created"] == 1


async def test_permission_denial_is_not_retried(
    import_client: AsyncClient,
    import_app: FastAPI,
    project_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = SleepRecorder()
    import_app.state.sleep = recorder.sleep
    adapter = ScriptedAdapter(failures=[PermissionDeniedError("403 from upstream")])
    _script_adapter(monkeypatch, import_app, adapter)

    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )

    assert response.status_code == 202
    assert adapter.fetch_calls == 1
    assert recorder.delays == []
    assert response.json()["reconciliation"]["excluded"] == {"permission_denied": 1}


async def test_fetch_failure_is_reconciled_without_aborting(
    import_client: AsyncClient,
    import_app: FastAPI,
    project_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = ScriptedAdapter(failures=[VersionUnavailableError("gone")], ids=("paper-1", "paper-2"))
    _script_adapter(monkeypatch, import_app, adapter)

    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )

    assert response.status_code == 202
    reconciliation = response.json()["reconciliation"]
    assert reconciliation["excluded"] == {"version_unavailable": 1}
    assert reconciliation["versions_created"] == 1
    assert reconciliation["intake"] == 1


async def test_checkpoint_resume_starts_from_last_committed_cursor(
    import_client: AsyncClient, import_app: FastAPI, project_id: uuid.UUID
) -> None:
    store = InMemoryCheckpointStore()
    store.put(
        Checkpoint(
            adapter="hf_seed",
            source_id="IN-01",
            cursor="2",
            upstream_revision="9f2c0a1d4e",
            retrieved_at=NOW,
            payload_digest="0" * 64,
            rights_status=RightsDecision.ALLOWED,
            adapter_version="1.0.0",
        )
    )
    import_app.state.checkpoints = {"hf_seed": store}

    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )

    assert response.status_code == 202
    reconciliation = response.json()["reconciliation"]
    assert reconciliation["intake"] == 2
    assert reconciliation["versions_created"] == 2
    committed = store.get("hf_seed")
    assert committed is not None
    assert committed.cursor is None


async def test_failed_import_releases_the_ledger_reservation(
    lenient_client: AsyncClient,
    import_app: FastAPI,
    memory_store: InMemoryStore,
    project_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = ScriptedAdapter(discover_error=RuntimeError("boom"))
    _script_adapter(monkeypatch, import_app, adapter)

    response = await lenient_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )

    assert response.status_code == 500
    assert await memory_store.ledger.available(project_id) == 10_000.0

    adapter.discover_error = None
    retry = await lenient_client.post(
        f"/v1/projects/{project_id}/imports", json=_body(), headers=_headers()
    )

    assert retry.status_code == 202
    assert await memory_store.ledger.available(project_id) == 10_000.0 - 2.5


async def test_openalex_query_is_recorded_in_the_import_path(
    import_client: AsyncClient, memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    response = await import_client.post(
        f"/v1/projects/{project_id}/imports", json=_source_body("openalex"), headers=_headers()
    )

    assert response.status_code == 202, response.text
    versions, _ = await memory_store.versions.list(project_id)
    event = (await memory_store.audit.list_for(project_id, versions[0].id))[0]
    stored = json.loads(
        await memory_store.artifacts.get(
            ArtifactRef(
                digest=json.loads(event.reason)["metadata_digest"],
                size=0,
                content_type="application/json",
            )
        )
    )
    assert stored["normalized"]["fields"]["query"] == "sparse routing"
