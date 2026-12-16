"""Integration fixtures for the store slice.

These tests run against the slice database (ruling R2). The schema is applied
with the real Alembic migration so the migration itself is exercised on every
run; each test starts from truncated tables.
"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.domain.types import (
    AuditEvent,
    Claim,
    EvidenceSpan,
    Provenance,
    RightsDecision,
    RightsUse,
    SourceVersionState,
    Version,
    Work,
)
from app.ingest.corpus import FixtureCorpus
from app.ingest.rights_matrix import canonical_rights_json, rights_record_id
from app.shared.rights import RightsRecord
from app.store.artifacts import LocalFileArtifactStore
from app.store.models import Base
from app.store.postgres import PostgresStore

DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql+asyncpg://secondlook:secondlook@localhost:54329/secondlook_a",
)
BACKEND_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_CORPUS = BACKEND_ROOT / "tests" / "fixtures" / "corpus"


@pytest.fixture(scope="session")
def migration_config() -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", DATABASE_URL)
    return config


@pytest.fixture(scope="session", autouse=True)
def migrated_database(migration_config: Config) -> Iterator[None]:
    command.upgrade(migration_config, "head")
    yield


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(DATABASE_URL, poolclass=NullPool)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
async def clean_tables(engine: AsyncEngine) -> AsyncIterator[None]:
    names = ", ".join(table.name for table in Base.metadata.sorted_tables)
    async with engine.begin() as connection:
        await connection.execute(text(f"TRUNCATE TABLE {names} RESTART IDENTITY CASCADE"))
    yield


@pytest.fixture
async def store(session_factory: async_sessionmaker[AsyncSession], tmp_path: Path) -> PostgresStore:
    return PostgresStore(
        session_factory,
        artifacts=LocalFileArtifactStore(tmp_path / "artifacts"),
    )


@pytest.fixture
async def client(store: PostgresStore) -> AsyncIterator[AsyncClient]:
    from app.main import create_app

    app = create_app()
    app.state.store = store
    app.state.corpus = FixtureCorpus(FIXTURE_CORPUS)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http_client:
        yield http_client


@pytest.fixture
def project_id() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def make_work(project_id: uuid.UUID) -> Callable[..., Work]:
    def _make(**overrides: Any) -> Work:
        values: dict[str, Any] = {
            "project_id": project_id,
            "actor": "test-actor",
            "provenance": Provenance(source="integration-test"),
            "canonical_id": f"work-{uuid.uuid4().hex}",
        }
        values.update(overrides)
        return Work(**values)

    return _make


@pytest.fixture
def make_version(project_id: uuid.UUID) -> Callable[..., Version]:
    def _make(work_id: uuid.UUID, **overrides: Any) -> Version:
        values: dict[str, Any] = {
            "project_id": project_id,
            "actor": "test-actor",
            "provenance": Provenance(source="integration-test"),
            "work_id": work_id,
            "source": "arxiv",
            "external_id": f"2401.{uuid.uuid4().hex[:6]}",
            "source_revision": "v1",
            "digest": "a" * 64,
        }
        values.update(overrides)
        return Version(**values)

    return _make


@pytest.fixture
def make_span(project_id: uuid.UUID) -> Callable[..., EvidenceSpan]:
    def _make(version_id: uuid.UUID, **overrides: Any) -> EvidenceSpan:
        values: dict[str, Any] = {
            "project_id": project_id,
            "actor": "test-actor",
            "provenance": Provenance(source="integration-test"),
            "version_id": version_id,
            "locator": "review-2#paragraph-3",
            "artifact_digest": "b" * 64,
            "text_digest": "c" * 64,
            "extractor": "fixture-v1",
        }
        values.update(overrides)
        return EvidenceSpan(**values)

    return _make


@pytest.fixture
def make_claim(project_id: uuid.UUID) -> Callable[..., Claim]:
    def _make(version_id: uuid.UUID, **overrides: Any) -> Claim:
        values: dict[str, Any] = {
            "project_id": project_id,
            "actor": "test-actor",
            "provenance": Provenance(source="integration-test"),
            "version_id": version_id,
            "claim_type": "observation",
            "text": "Accuracy improves with the proposed schedule.",
        }
        values.update(overrides)
        return Claim(**values)

    return _make


@pytest.fixture
def make_version_with_rights(
    store: PostgresStore,
    project_id: uuid.UUID,
    make_version: Callable[..., Version],
) -> Callable[..., Any]:
    """Create a version the way the ingest route does.

    Rights records are stored as content-addressed artefacts, the audit event
    carries ``rights_id``/``rights_digest``/``metadata_digest``, and
    ``Version.rights_id`` is the content-addressed rights-record id - never
    the audit event id.
    """

    async def _make(
        work_id: uuid.UUID,
        *,
        decisions: dict[RightsUse, RightsDecision] | None = None,
        state: SourceVersionState = SourceVersionState.VERIFIED,
        public_time: datetime | None = None,
        with_rights: bool = True,
    ) -> Version:
        version = make_version(work_id, state=state, public_time=public_time)
        if not with_rights:
            return await store.versions.create(version)
        decisions = decisions or {}
        uses = (
            RightsUse.METADATA_INDEXING,
            RightsUse.LOCAL_STORAGE,
            RightsUse.MODEL_PROCESSING,
            RightsUse.EXCERPTING,
        )
        records = tuple(
            RightsRecord(
                use=use,
                decision=decisions.get(use, RightsDecision.ALLOWED),
                basis="integration fixture",
                checked_at=datetime(2026, 1, 1, tzinfo=UTC),
                responsible_role="curator",
            )
            for use in uses
        )
        rights_payload = canonical_rights_json(records)
        rights_ref = await store.artifacts.put(rights_payload.encode(), "application/json")
        metadata_ref = await store.artifacts.put(
            json.dumps({"rights": json.loads(rights_payload)}).encode(), "application/json"
        )
        rights_id = rights_record_id(records)
        await store.audit.append(
            AuditEvent(
                project_id=project_id,
                actor="test-actor",
                provenance=Provenance(source="integration-test"),
                entity_type="version",
                entity_id=version.id,
                prior_revision=0,
                operation="corpus.imported",
                reason=json.dumps(
                    {
                        "metadata_digest": metadata_ref.digest,
                        "rights_digest": rights_ref.digest,
                        "rights_id": str(rights_id),
                    },
                    sort_keys=True,
                ),
                correlation_id=uuid.uuid4(),
            )
        )
        version = version.model_copy(update={"rights_id": rights_id})
        return await store.versions.create(version)

    return _make
