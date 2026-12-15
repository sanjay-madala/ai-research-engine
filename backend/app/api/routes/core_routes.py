"""Core routes: sealed snapshot manifests and the audit view.

Registration (orchestrator applies in ``app/api/router.py``):
``api_router.include_router(core_routes.router)``
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any, Protocol, cast

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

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
from app.store.base import Repository, Store
from app.store.postgres import correlation_scope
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

def get_correlation_id(x_correlation_id: str | None = Header(default=None)) -> uuid.UUID:
    if x_correlation_id:
        try:
            return uuid.UUID(x_correlation_id)
        except ValueError:
            return uuid.uuid5(uuid.NAMESPACE_URL, x_correlation_id)
    return uuid.uuid4()


ActorDep = Annotated[str, Depends(get_actor)]
CorrelationDep = Annotated[uuid.UUID, Depends(get_correlation_id)]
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


def _request_digest(project_id: uuid.UUID, body: SnapshotRequest, cutoff: datetime | None) -> str:
    # Project-scoped and normalized: the same instant in another offset, or the
    # same key in another project, must not collide with this request.
    document = body.model_dump(mode="json")
    document["cutoff"] = cutoff.isoformat() if cutoff is not None else None
    document["project_id"] = str(project_id)
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"))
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


class SessionScopedRepository(Protocol):
    """The Postgres repository extras used to read and write one transaction."""

    async def list_in_session(
        self,
        session: AsyncSession,
        project_id: uuid.UUID,
        cursor: str | None = None,
        limit: int = 50,
    ) -> tuple[list[Any], str | None]: ...

    async def create_in_session(self, session: AsyncSession, record: Any) -> Any: ...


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


async def _iter_records(
    store: Store,
    project_id: uuid.UUID,
    entity_types: list[str],
    session: AsyncSession | None,
) -> AsyncIterator[tuple[str, MutableRecord]]:
    """Stream records; with a session every read shares one transaction."""
    for name in entity_types:
        repository: Repository[Any] = getattr(store, name)
        cursor: str | None = None
        while True:
            if session is not None:
                reader = cast(SessionScopedRepository, repository)
                page, cursor = await reader.list_in_session(session, project_id, cursor, 100)
            else:
                page, cursor = await repository.list(project_id, cursor, 100)
            for record in page:
                yield name, record
            if cursor is None:
                break


async def _seal_snapshot(
    *,
    store: Store,
    session: AsyncSession | None,
    project_id: uuid.UUID,
    actor: str,
    body: SnapshotRequest,
    cutoff: datetime | None,
) -> SnapshotResponse:
    entity_types, id_filter = _parse_filters(body.filters)
    record_hashes: dict[str, str] = {}
    by_type: dict[str, int] = {}
    excluded_post_cutoff = 0
    excluded_unavailable = 0
    excluded_by_filter = 0

    async for name, record in _iter_records(store, project_id, entity_types, session):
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
    if session is not None:
        writer = cast(SessionScopedRepository, store.snapshots)
        await writer.create_in_session(session, snapshot)
    else:
        await store.snapshots.create(snapshot)

    return SnapshotResponse(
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


@router.post("/snapshots", status_code=201, response_model=SnapshotResponse)
async def create_snapshot(
    project_id: uuid.UUID,
    body: SnapshotRequest,
    correlation_id: CorrelationDep,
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
    request_digest = _request_digest(project_id, body, cutoff)

    with correlation_scope(correlation_id):
        run_once = getattr(store.idempotency, "run_once", None)
        if run_once is not None:

            async def action(session: AsyncSession) -> dict[str, Any]:
                response = await _seal_snapshot(
                    store=store,
                    session=session,
                    project_id=project_id,
                    actor=actor,
                    body=body,
                    cutoff=cutoff,
                )
                return response.model_dump(mode="json")

            stored = await run_once(project_id, idempotency_key, request_digest, action)
            return SnapshotResponse.model_validate(stored)

        existing = await store.idempotency.get(project_id, idempotency_key)
        if existing is not None:
            if existing.request_digest != request_digest:
                raise Conflict(
                    "idempotency_conflict",
                    "Idempotency-Key was reused with a different request",
                    field="Idempotency-Key",
                )
            return SnapshotResponse.model_validate(existing.response)

        response = await _seal_snapshot(
            store=store,
            session=None,
            project_id=project_id,
            actor=actor,
            body=body,
            cutoff=cutoff,
        )
        await store.idempotency.put(
            IdempotencyRecord(
                project_id=project_id,
                key=idempotency_key,
                request_digest=request_digest,
                response=response.model_dump(mode="json"),
            )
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
