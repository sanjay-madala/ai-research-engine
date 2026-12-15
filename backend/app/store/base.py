"""Frozen store and artefact interfaces.

Owned by the orchestrator. Implementations live in app/store/ (Postgres) and
are provided by the store slice. Tests use tests/support/memory_store.py.
"""

from __future__ import annotations

import typing
import uuid
from typing import TypeVar

from pydantic import BaseModel, ConfigDict

from app.domain.types import (
    AuditEvent,
    Candidate,
    Claim,
    Criticism,
    EvidenceSpan,
    Finding,
    LedgerEntry,
    Mechanism,
    MutableRecord,
    Protocol,
    Relation,
    Run,
    SearchLog,
    Snapshot,
    Submission,
    Version,
    Work,
)
from app.shared.idempotency import IdempotencyRecord

T = TypeVar("T", bound=MutableRecord)


class ArtifactRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    digest: str
    size: int
    content_type: str
    version_id: str | None = None


class Repository(typing.Protocol[T]):
    async def create(self, record: T) -> T: ...

    async def get(self, project_id: uuid.UUID, record_id: uuid.UUID) -> T | None: ...

    async def update(self, record: T, expected_revision: int) -> T: ...

    async def list(
        self, project_id: uuid.UUID, cursor: str | None = None, limit: int = 50
    ) -> tuple[list[T], str | None]: ...


class ArtifactStore(typing.Protocol):
    async def put(self, data: bytes, content_type: str) -> ArtifactRef: ...

    async def get(self, ref: ArtifactRef) -> bytes: ...

    async def exists(self, digest: str) -> bool: ...


class AuditLog(typing.Protocol):
    async def append(self, event: AuditEvent) -> AuditEvent: ...

    async def list_for(self, project_id: uuid.UUID, entity_id: uuid.UUID) -> list[AuditEvent]: ...


class Ledger(typing.Protocol):
    async def reserve(self, entry: LedgerEntry) -> LedgerEntry: ...

    async def settle(self, reservation_id: uuid.UUID, actual_cost: float) -> LedgerEntry: ...

    async def release(self, reservation_id: uuid.UUID) -> None: ...

    async def available(self, project_id: uuid.UUID) -> float: ...


class IdempotencyGuard(typing.Protocol):
    def get(self, key: str) -> IdempotencyRecord | None: ...

    def put(self, record: IdempotencyRecord) -> None: ...


class Store(typing.Protocol):
    works: Repository[Work]
    versions: Repository[Version]
    submissions: Repository[Submission]
    evidence_spans: Repository[EvidenceSpan]
    claims: Repository[Claim]
    mechanisms: Repository[Mechanism]
    criticisms: Repository[Criticism]
    relations: Repository[Relation]
    snapshots: Repository[Snapshot]
    candidates: Repository[Candidate]
    search_logs: Repository[SearchLog]
    protocols: Repository[Protocol]
    runs: Repository[Run]
    findings: Repository[Finding]
    audit: AuditLog
    ledger: Ledger
    idempotency: IdempotencyGuard
    artifacts: ArtifactStore
