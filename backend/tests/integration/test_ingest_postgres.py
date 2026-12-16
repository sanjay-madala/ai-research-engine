"""Ingest transaction safety against the real Postgres store (N4).

The discovery cursor must not outrun a rolled-back import, and a retried import
must reuse its deterministic ledger reservation instead of reserving twice.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.domain.types import DecisionCategory, RightsDecision, RightsUse
from app.ingest.adapter import (
    Checkpoint,
    CheckpointStore,
    DiscoveryPage,
    InMemoryCheckpointStore,
    NormalizedRecord,
    RawRecord,
)
from app.ingest.corpus import FixtureCorpus
from app.ingest.retry import TransientSourceError
from app.main import create_app
from app.shared.rights import RightsRecord
from app.store.postgres import PostgresStore

BACKEND_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_CORPUS = BACKEND_ROOT / "tests" / "fixtures" / "corpus"
CORPUS = FixtureCorpus(FIXTURE_CORPUS)
NOW = datetime(2026, 12, 16, tzinfo=UTC)
IDEMPOTENCY_KEY = "pg-import-key"
HEADERS = {"X-Actor": "curator-1", "X-Role": "curator", "Idempotency-Key": IDEMPOTENCY_KEY}
BODY = {
    "source": "hf_seed",
    "revision": CORPUS.entry("hf_seed").revision,
    "manifest_digest": CORPUS.manifest_digest("hf_seed"),
    "policy": "metadata-only",
}


def _allowed_rights() -> tuple[RightsRecord, ...]:
    return tuple(
        RightsRecord(
            use=use,
            decision=RightsDecision.ALLOWED,
            basis="integration fixture",
            checked_at=NOW,
            responsible_role="curator",
        )
        for use in RightsUse
    )


class PagedAdapter:
    """Paginated adapter that resumes from the shared checkpoint and can fail a page."""

    source_id = "IN-01"
    source_name = "hf_seed"
    adapter_version = "test-1.0"

    def __init__(
        self,
        failures_remaining: dict[str, int],
        ids: tuple[str, ...],
        *,
        checkpoints: CheckpointStore | None = None,
        page_size: int = 1,
    ) -> None:
        self.failures_remaining = failures_remaining
        self.ids = ids
        self.page_size = page_size
        self._checkpoints: CheckpointStore = checkpoints or InMemoryCheckpointStore()
        self._cursor: str | None = None
        self._retrieved_at = NOW

    @property
    def retrieved_at(self) -> datetime:
        return self._retrieved_at

    def rights_for(self, artefact_id: str) -> tuple[RightsRecord, ...]:
        return _allowed_rights()

    def resume_cursor(self) -> str | None:
        committed = self._checkpoints.get(self.source_name)
        return committed.cursor if committed is not None else None

    async def discover(self, cursor: str | None = None) -> DiscoveryPage:
        effective = cursor if cursor is not None else self.resume_cursor()
        start = int(effective) if effective else 0
        remaining = self.failures_remaining.get(str(start), 0)
        if remaining > 0:
            self.failures_remaining[str(start)] = remaining - 1
            raise TransientSourceError("upstream timeout")
        page = self.ids[start : start + self.page_size]
        next_cursor = (
            str(start + self.page_size) if start + self.page_size < len(self.ids) else None
        )
        self._cursor = next_cursor
        return DiscoveryPage(
            cursor=effective,
            next_cursor=next_cursor,
            external_ids=page,
            upstream_revision="fixture-rev",
            retrieved_at=self._retrieved_at,
            payload_digest="0" * 64,
        )

    async def fetch_metadata(self, external_id: str) -> RawRecord:
        return RawRecord(external_id=external_id, revision="v1", payload=b'{"title": "Paged"}')

    async def fetch_version(self, external_id: str, revision: str) -> RawRecord:
        return await self.fetch_metadata(external_id)

    async def normalize(self, raw: RawRecord) -> NormalizedRecord:
        return NormalizedRecord(
            source=self.source_name,
            external_id=raw.external_id,
            revision=raw.revision,
            title="Paged paper",
            year=2021,
            decision="Reject",
            normalized_decision=DecisionCategory.PEER_REVIEWED_REJECTION,
        )

    def checkpoint(self) -> Checkpoint:
        committed = Checkpoint(
            adapter=self.source_name,
            source_id=self.source_id,
            cursor=self._cursor,
            upstream_revision="fixture-rev",
            retrieved_at=self._retrieved_at,
            payload_digest="0" * 64,
            rights_status=RightsDecision.ALLOWED,
            adapter_version=self.adapter_version,
        )
        self._checkpoints.put(committed)
        return committed


async def test_retry_after_mid_discovery_failure_keeps_every_record_and_one_settled_reservation(
    store: PostgresStore,
    session_factory: async_sessionmaker[AsyncSession],
    project_id: uuid.UUID,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = create_app()
    app.state.store = store
    app.state.corpus = FixtureCorpus(FIXTURE_CORPUS)

    async def sleep(delay: float) -> None:
        return None

    app.state.sleep = sleep
    failures_remaining = {"2": 4}
    monkeypatch.setattr(
        app.state.corpus,
        "adapter_for",
        lambda source, **kwargs: PagedAdapter(
            failures_remaining, ("p1", "p2", "p3"), **kwargs
        ),
    )
    url = f"/v1/projects/{project_id}/imports"
    transport = ASGITransport(app=app)

    async with AsyncClient(transport=transport, base_url="http://test") as client:
        first = await client.post(url, json=BODY, headers=HEADERS)
        assert first.status_code == 429, first.text

        second = await client.post(url, json=BODY, headers=HEADERS)
        assert second.status_code == 202, second.text

    versions, _ = await store.versions.list(project_id)
    external_ids = [version.external_id for version in versions]
    assert sorted(external_ids) == ["p1", "p2", "p3"]
    assert len(external_ids) == len(set(external_ids))

    async with session_factory() as session:
        rows = (
            await session.execute(
                text(
                    "SELECT reservation_id, status, actual_cost FROM ledger_reservations "
                    "WHERE project_id = :pid"
                ),
                {"pid": project_id},
            )
        ).all()
    assert len(rows) == 1
    reservation_id, status, actual_cost = rows[0]
    assert reservation_id == uuid.uuid5(
        uuid.NAMESPACE_URL, f"import-reservation:{project_id}:{IDEMPOTENCY_KEY}"
    )
    assert status == "settled"
    assert float(actual_cost) == 2.5
