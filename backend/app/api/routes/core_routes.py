"""Core routes: sealed snapshot manifests and the audit view.

Registration (orchestrator applies in ``app/api/router.py``):
``api_router.include_router(core_routes.router)``
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_actor, get_idempotency_key, get_role, get_store, require_role
from app.domain.errors import Conflict, InvalidScientificInput
from app.domain.types import (
    AuditEvent,
    Mode,
    MutableRecord,
    Provenance,
    Role,
    Snapshot,
    utc_now,
)
from app.shared.idempotency import IdempotencyRecord
from app.store.base import IdempotencyGuard, Repository, Store
from app.store.replay_guard import manifest_digest, record_hash, record_public_time

router = APIRouter(prefix="/projects/{project_id}", tags=["core"])

_MEMBER_ROLES = frozenset(
    {
        Role.RESEARCH_DIRECTOR,
        Role.CURATOR,
        Role.SCIENTIST,
        Role.RESEARCH_ENGINEER,
        Role.OPERATOR,
        Role.INDEPENDENT_EVALUATOR,
    }
)
SNAPSHOT_WRITE_ROLES = _MEMBER_ROLES
AUDIT_READ_ROLES = _MEMBER_ROLES

COLLECTIONS = (
    "works",
    "versions",
    "submissions",
    "evidence_spans",
    "claims",
    "mechanisms",
    "criticisms",
    "relations",
    "snapshots",
    "candidates",
    "search_logs",
    "protocols",
    "runs",
    "findings",
)
ALLOWED_FILTERS = frozenset({"entity_types", "ids"})
INDEX_VERSION = "index-v1"

ActorDep = Annotated[str, Depends(get_actor)]
RoleDep = Annotated[Role, Depends(get_role)]
IdempotencyKeyDep = Annotated[str, Depends(get_idempotency_key)]
StoreDep = Annotated[Store, Depends(get_store)]


class SnapshotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Mode
    cutoff: datetime | None = None
    filters: dict[str, Any] = Field(default_factory=dict)
    rights_version: str = "rights-v1"


class SnapshotResponse(BaseModel):
    snapshot_id: uuid.UUID
    manifest_digest: str
    sealed_at: datetime
    coverage: dict[str, Any]


def _request_digest(body: BaseModel) -> str:
    canonical = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _normalized_cutoff(body: SnapshotRequest) -> datetime | None:
    cutoff = body.cutoff
    if cutoff is None:
        return None
    if cutoff.tzinfo is None:
        raise InvalidScientificInput(
            "cutoff_must_be_utc", "cutoff must be timezone-aware UTC", field="cutoff"
        )
    return cutoff.astimezone(UTC)


def _parse_filters(filters: dict[str, Any]) -> tuple[list[str], set[uuid.UUID] | None]:
    unknown = sorted(set(filters) - ALLOWED_FILTERS)
    if unknown:
        raise InvalidScientificInput(
            "unsupported_filter",
            f"unsupported filter keys: {', '.join(unknown)}",
            field="filters",
        )
    entity_types = filters.get("entity_types", list(COLLECTIONS))
    if not isinstance(entity_types, list) or not all(
        isinstance(item, str) for item in entity_types
    ):
        raise InvalidScientificInput(
            "invalid_filter", "entity_types must be a list of collection names", field="entity_types"
        )
    unknown_types = [item for item in entity_types if item not in COLLECTIONS]
    if unknown_types:
        raise InvalidScientificInput(
            "unknown_entity_type",
            f"unknown entity types: {', '.join(unknown_types)}",
            field="entity_types",
        )
    ids: set[uuid.UUID] | None = None
    raw_ids = filters.get("ids")
    if raw_ids is not None:
        if not isinstance(raw_ids, list):
            raise InvalidScientificInput(
                "invalid_filter", "ids must be a list of UUIDs", field="ids"
            )
        try:
            ids = {uuid.UUID(str(item)) for item in raw_ids}
        except ValueError as exc:
            raise InvalidScientificInput(
                "invalid_filter", "ids must be valid UUIDs", field="ids"
            ) from exc
    return list(entity_types), ids


async def _all_records(repository: Repository[Any], project_id: uuid.UUID) -> list[MutableRecord]:
    records: list[MutableRecord] = []
    cursor: str | None = None
    while True:
        page, cursor = await repository.list(project_id, cursor=cursor, limit=100)
        records.extend(page)
        if cursor is None:
            return records


async def _idempotent_get(guard: IdempotencyGuard, key: str) -> IdempotencyRecord | None:
    aget = getattr(guard, "aget", None)
    if aget is not None:
        record: IdempotencyRecord | None = await aget(key)
        return record
    return guard.get(key)


async def _idempotent_put(guard: IdempotencyGuard, record: IdempotencyRecord) -> None:
    aput = getattr(guard, "aput", None)
    if aput is not None:
        await aput(record)
        return
    guard.put(record)


@router.post("/snapshots", status_code=201, response_model=SnapshotResponse)
async def create_snapshot(
    project_id: uuid.UUID,
    body: SnapshotRequest,
    actor: ActorDep,
    role: RoleDep,
    idempotency_key: IdempotencyKeyDep,
    store: StoreDep,
) -> SnapshotResponse:
    require_role(role, SNAPSHOT_WRITE_ROLES)
    cutoff = _normalized_cutoff(body)
    if body.mode == Mode.HISTORICAL_REPLAY and cutoff is None:
        raise InvalidScientificInput(
            "cutoff_required", "historical replay requires a cutoff", field="cutoff"
        )

    request_digest = _request_digest(body)
    stored = await _idempotent_get(store.idempotency, idempotency_key)
    if stored is not None:
        if stored.request_digest != request_digest:
            raise Conflict(
                "idempotency_conflict",
                "Idempotency-Key was reused with a different request",
                field="Idempotency-Key",
            )
        return SnapshotResponse.model_validate(stored.response)

    entity_types, id_filter = _parse_filters(body.filters)
    record_hashes: dict[str, str] = {}
    by_type: dict[str, int] = {}
    excluded_post_cutoff = 0
    excluded_unavailable = 0
    excluded_by_filter = 0

    for name in entity_types:
        repository: Repository[Any] = getattr(store, name)
        for record in await _all_records(repository, project_id):
            if id_filter is not None and record.id not in id_filter:
                excluded_by_filter += 1
                continue
            public_time = record_public_time(record)
            if cutoff is not None:
                if public_time is None:
                    excluded_unavailable += 1
                    continue
                if public_time > cutoff:
                    excluded_post_cutoff += 1
                    continue
            record_hashes[str(record.id)] = record_hash(record)
            by_type[name] = by_type.get(name, 0) + 1

    policy_version = f"rights:{body.rights_version}"
    digest = manifest_digest(
        mode=body.mode,
        cutoff=cutoff,
        policy_version=policy_version,
        index_version=INDEX_VERSION,
        record_hashes=record_hashes,
    )
    sealed_at = utc_now()
    snapshot = Snapshot(
        project_id=project_id,
        actor=actor,
        provenance=Provenance(source="api.snapshots"),
        mode=body.mode,
        permitted_record_ids=tuple(
            uuid.UUID(record_id) for record_id in sorted(record_hashes)
        ),
        record_hashes=record_hashes,
        cutoff=cutoff,
        policy_version=policy_version,
        index_version=INDEX_VERSION,
        manifest_digest=digest,
        sealed_at=sealed_at,
    )
    await store.snapshots.create(snapshot)

    response = SnapshotResponse(
        snapshot_id=snapshot.id,
        manifest_digest=digest,
        sealed_at=sealed_at,
        coverage={
            "mode": body.mode.value,
            "cutoff": cutoff.isoformat() if cutoff is not None else None,
            "included": len(record_hashes),
            "by_type": by_type,
            "excluded_post_cutoff": excluded_post_cutoff,
            "excluded_unavailable": excluded_unavailable,
            "excluded_by_filter": excluded_by_filter,
        },
    )
    await _idempotent_put(
        store.idempotency,
        IdempotencyRecord(
            key=idempotency_key,
            request_digest=request_digest,
            response=response.model_dump(mode="json"),
        ),
    )
    return response


@router.get("/audit/{entity_id}")
async def read_audit(
    project_id: uuid.UUID,
    entity_id: uuid.UUID,
    actor: ActorDep,
    role: RoleDep,
    store: StoreDep,
) -> dict[str, list[AuditEvent]]:
    require_role(role, AUDIT_READ_ROLES)
    events = await store.audit.list_for(project_id, entity_id)
    return {"events": events}
