"""In-memory store for slice unit tests.

Owned by the orchestrator; frozen like the contracts. Integration tests use
the Postgres implementation from app/store/postgres.py.
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from app.domain.errors import BudgetConflict, Conflict, RevisionConflict
from app.domain.types import AuditEvent, LedgerEntry, MutableRecord
from app.shared.idempotency import Action, IdempotencyRecord
from app.store.base import ArtifactRef


class InMemoryRepository[T: MutableRecord]:
    def __init__(self) -> None:
        self._items: dict[tuple[uuid.UUID, uuid.UUID], T] = {}

    async def create(self, record: T) -> T:
        key = (record.project_id, record.id)
        if key in self._items:
            raise Conflict("duplicate_record", f"record {record.id} already exists")
        self._items[key] = record
        return record

    async def get(self, project_id: uuid.UUID, record_id: uuid.UUID) -> T | None:
        return self._items.get((project_id, record_id))

    async def update(self, record: T, expected_revision: int) -> T:
        key = (record.project_id, record.id)
        current = self._items.get(key)
        if current is None:
            raise Conflict("not_found", f"record {record.id} does not exist")
        if current.revision != expected_revision:
            raise RevisionConflict(record.__class__.__name__, expected_revision, current.revision)
        if record.revision != expected_revision + 1:
            raise Conflict("invalid_revision", "update must advance revision by one", field="revision")
        self._items[key] = record
        return record

    async def list(
        self, project_id: uuid.UUID, cursor: str | None = None, limit: int = 50
    ) -> tuple[list[T], str | None]:
        rows = sorted(
            (r for (pid, _), r in self._items.items() if pid == project_id),
            key=lambda r: (r.created_at, str(r.id)),
        )
        start = int(cursor) if cursor else 0
        page = rows[start : start + limit]
        next_cursor = str(start + limit) if start + limit < len(rows) else None
        return page, next_cursor


class InMemoryAuditLog:
    def __init__(self) -> None:
        self.events: list[AuditEvent] = []

    async def append(self, event: AuditEvent) -> AuditEvent:
        self.events.append(event)
        return event

    async def list_for(self, project_id: uuid.UUID, entity_id: uuid.UUID) -> list[AuditEvent]:
        return [e for e in self.events if e.project_id == project_id and e.entity_id == entity_id]


@dataclass
class Reservation:
    entry: LedgerEntry
    amount: float


@dataclass
class InMemoryLedger:
    ceiling_usd: float = 10_000.0
    settled: dict[uuid.UUID, float] = field(default_factory=dict)
    reservations: dict[uuid.UUID, Reservation] = field(default_factory=dict)

    def _committed(self) -> float:
        return sum(self.settled.values()) + sum(r.amount for r in self.reservations.values())

    async def reserve(self, entry: LedgerEntry) -> LedgerEntry:
        amount = entry.quantity * float(entry.rate_version.split("=")[-1])
        if self.ceiling_usd - self._committed() < amount:
            raise BudgetConflict()
        self.reservations[entry.reservation_id] = Reservation(entry=entry, amount=amount)
        return entry

    async def settle(self, reservation_id: uuid.UUID, actual_cost: float) -> LedgerEntry:
        reservation = self.reservations.pop(reservation_id)
        self.settled[reservation_id] = actual_cost
        return reservation.entry.model_copy(update={"actual_cost": actual_cost})

    async def release(self, reservation_id: uuid.UUID) -> None:
        self.reservations.pop(reservation_id, None)

    async def available(self, project_id: uuid.UUID) -> float:
        return self.ceiling_usd - self._committed()


class InMemoryIdempotency:
    def __init__(self) -> None:
        self._records: dict[tuple[uuid.UUID, str], IdempotencyRecord] = {}
        self._locks: dict[tuple[uuid.UUID, str], asyncio.Lock] = {}

    async def get(self, project_id: uuid.UUID, key: str) -> IdempotencyRecord | None:
        return self._records.get((project_id, key))

    async def put(self, record: IdempotencyRecord) -> None:
        self._records.setdefault((record.project_id, record.key), record)

    async def run_once(self, record: IdempotencyRecord, action: Action) -> dict[str, object]:
        lock = self._locks.setdefault((record.project_id, record.key), asyncio.Lock())
        async with lock:
            existing = self._records.get((record.project_id, record.key))
            if existing is not None:
                if existing.request_digest != record.request_digest:
                    raise Conflict("idempotency_conflict", "same key with a different request digest")
                return existing.response
            response = await action()
            self._records[(record.project_id, record.key)] = IdempotencyRecord(
                project_id=record.project_id,
                key=record.key,
                request_digest=record.request_digest,
                response=response,
            )
            return response


@dataclass
class InMemoryArtifactStore:
    blobs: dict[str, bytes] = field(default_factory=dict)

    async def put(self, data: bytes, content_type: str) -> ArtifactRef:
        digest = hashlib.sha256(data).hexdigest()
        self.blobs[digest] = data
        return ArtifactRef(digest=digest, size=len(data), content_type=content_type)

    async def get(self, ref: ArtifactRef) -> bytes:
        return self.blobs[ref.digest]

    async def exists(self, digest: str) -> bool:
        return digest in self.blobs


@dataclass
class InMemoryStore:
    works: InMemoryRepository
    versions: InMemoryRepository
    submissions: InMemoryRepository
    evidence_spans: InMemoryRepository
    claims: InMemoryRepository
    mechanisms: InMemoryRepository
    criticisms: InMemoryRepository
    relations: InMemoryRepository
    snapshots: InMemoryRepository
    candidates: InMemoryRepository
    search_logs: InMemoryRepository
    protocols: InMemoryRepository
    runs: InMemoryRepository
    findings: InMemoryRepository
    audit: InMemoryAuditLog
    ledger: InMemoryLedger
    idempotency: InMemoryIdempotency
    artifacts: InMemoryArtifactStore

    @classmethod
    def create(cls, ceiling_usd: float = 10_000.0) -> InMemoryStore:
        return cls(
            works=InMemoryRepository(),
            versions=InMemoryRepository(),
            submissions=InMemoryRepository(),
            evidence_spans=InMemoryRepository(),
            claims=InMemoryRepository(),
            mechanisms=InMemoryRepository(),
            criticisms=InMemoryRepository(),
            relations=InMemoryRepository(),
            snapshots=InMemoryRepository(),
            candidates=InMemoryRepository(),
            search_logs=InMemoryRepository(),
            protocols=InMemoryRepository(),
            runs=InMemoryRepository(),
            findings=InMemoryRepository(),
            audit=InMemoryAuditLog(),
            ledger=InMemoryLedger(ceiling_usd=ceiling_usd),
            idempotency=InMemoryIdempotency(),
            artifacts=InMemoryArtifactStore(),
        )


def by_ids(records: Sequence[MutableRecord], ids: Sequence[uuid.UUID]) -> list[MutableRecord]:
    index = {r.id: r for r in records}
    return [index[i] for i in ids if i in index]
