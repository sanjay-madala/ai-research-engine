"""Core routes: sealed snapshot manifests and the audit view.

Registration (orchestrator applies in ``app/api/router.py``):
``api_router.include_router(core_routes.router)``
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_actor, get_idempotency_key, get_role, get_store, require_role
from app.domain.errors import InvalidScientificInput
from app.domain.types import (
    AuditEvent,
    Mode,
    MutableRecord,
    Provenance,
    RightsDecision,
    RightsUse,
    Role,
    Snapshot,
    Version,
    utc_now,
)
from app.ingest.coverage import benchmark_eligible
from app.shared.idempotency import IdempotencyRecord, canonical_request_digest
from app.shared.rights import RightsRecord
from app.store.base import ArtifactRef, Repository, Store
from app.store.postgres import correlation_scope, current_correlation_id
from app.store.replay_guard import manifest_digest, record_hash, record_public_time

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

# Uses that a sealed evidence snapshot implies (ruling R16): discovery reads
# it, models and exports process it, and it is stored locally. execution,
# external_model_transfer and redistribution are not implied by an internal
# pilot snapshot.
SNAPSHOT_USES: tuple[RightsUse, ...] = (
    RightsUse.METADATA_INDEXING,
    RightsUse.LOCAL_STORAGE,
    RightsUse.MODEL_PROCESSING,
    RightsUse.EXCERPTING,
)


def get_correlation_id(x_trace_id: str | None = Header(default=None)) -> uuid.UUID:
    if x_trace_id:
        try:
            return uuid.UUID(x_trace_id)
        except ValueError:
            return uuid.uuid5(uuid.NAMESPACE_URL, x_trace_id)
    return uuid.uuid4()


async def correlation_dependency(
    correlation_id: Annotated[uuid.UUID, Depends(get_correlation_id)],
) -> AsyncIterator[None]:
    """Bind one correlation id for every audit event caused by this request."""
    with correlation_scope(correlation_id):
        yield


ActorDep = Annotated[str, Depends(get_actor)]
RoleDep = Annotated[Role, Depends(get_role)]
IdempotencyKeyDep = Annotated[str, Depends(get_idempotency_key)]
StoreDep = Annotated[Store, Depends(get_store)]

router = APIRouter(
    prefix="/projects/{project_id}",
    tags=["core"],
    dependencies=[Depends(correlation_dependency)],
)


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
    # One shared canonicalization (R13). The payload is project-scoped and the
    # cutoff is normalized, so the same instant in another offset replays.
    document = body.model_dump(mode="json")
    document["cutoff"] = cutoff.isoformat() if cutoff is not None else None
    return canonical_request_digest({"project_id": str(project_id), "body": document})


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


async def _collect_records(
    store: Store, project_id: uuid.UUID, entity_types: list[str]
) -> list[tuple[str, MutableRecord]]:
    """Read every selected collection inside the caller's transaction."""
    collected: list[tuple[str, MutableRecord]] = []
    for name in entity_types:
        repository: Repository[Any] = getattr(store, name)
        cursor: str | None = None
        while True:
            page, cursor = await repository.list(project_id, cursor=cursor, limit=100)
            collected.extend((name, record) for record in page)
            if cursor is None:
                break
    return collected


async def _artifact_json(store: Store, digest: str) -> Any:
    try:
        payload = await store.artifacts.get(
            ArtifactRef(digest=digest, size=0, content_type="application/json")
        )
    except FileNotFoundError:
        return None
    try:
        return json.loads(payload)
    except json.JSONDecodeError:
        return None


async def _version_rights(
    store: Store, project_id: uuid.UUID, version: Version
) -> tuple[RightsRecord, ...]:
    """Resolve the durable per-use rights records recorded at import.

    Ingest stores the canonical rights JSON as a content-addressed artefact and
    sets ``Version.rights_id`` to its content-addressed record id (not an audit
    event id); the audit event's reason carries ``rights_id``, ``rights_digest``
    and ``metadata_digest``. Missing or unreadable data stays unknown.
    """
    if version.rights_id is None:
        return ()
    events = await store.audit.list_for(project_id, version.id)
    reason: dict[str, Any] | None = None
    for event in events:
        try:
            candidate = json.loads(event.reason)
        except (TypeError, json.JSONDecodeError):
            continue
        if not isinstance(candidate, dict):
            continue
        if event.id == version.rights_id or candidate.get("rights_id") == str(version.rights_id):
            reason = candidate
            break
    if reason is None:
        return ()

    entries: Any = ()
    rights_digest = reason.get("rights_digest")
    if isinstance(rights_digest, str):
        entries = await _artifact_json(store, rights_digest)
    if not entries:
        metadata_digest = reason.get("metadata_digest")
        if isinstance(metadata_digest, str):
            document = await _artifact_json(store, metadata_digest)
            if isinstance(document, dict):
                entries = document.get("rights", ())

    records: list[RightsRecord] = []
    for entry in entries if isinstance(entries, list) else ():
        try:
            records.append(
                RightsRecord(
                    use=RightsUse(entry["use"]),
                    decision=RightsDecision(entry["decision"]),
                    basis=str(entry["basis"]),
                    checked_at=datetime.fromisoformat(entry["checked_at"]),
                    responsible_role=str(entry["responsible_role"]),
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    return tuple(records)


def _rights_blocker(records: tuple[RightsRecord, ...]) -> str | None:
    """First implied use that is not explicitly allowed, as ``use:decision``."""
    for use in SNAPSHOT_USES:
        decision = RightsDecision.UNKNOWN
        for record in records:
            if record.use == use:
                decision = record.decision
                break
        if decision is not RightsDecision.ALLOWED:
            return f"{use.value}:{decision.value}"
    return None


async def _seal_snapshot(
    *,
    store: Store,
    project_id: uuid.UUID,
    actor: str,
    body: SnapshotRequest,
    cutoff: datetime | None,
) -> SnapshotResponse:
    requested_types, id_filter = _parse_filters(body.filters)
    collected = await _collect_records(store, project_id, requested_types)
    # Read every version regardless of the requested entity types: derived
    # records carry a version_id and must never outlive a version that is not
    # permitted in this snapshot.
    all_versions = [
        record
        for _, record in await _collect_records(store, project_id, ["versions"])
        if isinstance(record, Version)
    ]
    versions_requested = "versions" in requested_types

    record_hashes: dict[str, str] = {}
    by_type: dict[str, int] = {}
    excluded_post_cutoff = 0
    excluded_unavailable = 0
    excluded_by_filter = 0
    excluded_ineligible_state = 0
    excluded_rights: dict[str, int] = {}
    excluded_versions: set[uuid.UUID] = set()
    known_versions: set[uuid.UUID] = set()
    excluded_version_blocked = 0

    def time_eligible(record: MutableRecord) -> bool:
        nonlocal excluded_unavailable, excluded_post_cutoff
        if cutoff is None:
            return True
        public_time = record_public_time(record)
        if public_time is None:
            excluded_unavailable += 1
            return False
        if public_time > cutoff:
            excluded_post_cutoff += 1
            return False
        return True

    for version in all_versions:
        known_versions.add(version.id)
        selected = versions_requested and (id_filter is None or version.id in id_filter)
        if versions_requested and not selected:
            excluded_by_filter += 1
        public_time = record_public_time(version)
        if cutoff is not None:
            if public_time is None:
                excluded_versions.add(version.id)
                if selected:
                    excluded_unavailable += 1
                continue
            if public_time > cutoff:
                excluded_versions.add(version.id)
                if selected:
                    excluded_post_cutoff += 1
                continue
        if not benchmark_eligible([version]):
            excluded_versions.add(version.id)
            if selected:
                excluded_ineligible_state += 1
            continue
        blocker = _rights_blocker(await _version_rights(store, project_id, version))
        if blocker is not None:
            excluded_versions.add(version.id)
            if selected:
                excluded_rights[blocker] = excluded_rights.get(blocker, 0) + 1
            continue
        if selected:
            record_hashes[str(version.id)] = record_hash(version)
            by_type["versions"] = by_type.get("versions", 0) + 1

    for name, record in collected:
        if isinstance(record, Version):
            continue
        if id_filter is not None and record.id not in id_filter:
            excluded_by_filter += 1
            continue
        if not time_eligible(record):
            continue
        linked_version = getattr(record, "version_id", None)
        if linked_version is not None and (
            linked_version in excluded_versions or linked_version not in known_versions
        ):
            excluded_version_blocked += 1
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
    await store.audit.append(
        AuditEvent(
            project_id=project_id,
            actor=actor,
            provenance=Provenance(source="api.snapshots"),
            entity_type="Snapshot",
            entity_id=snapshot.id,
            prior_revision=0,
            operation="snapshot.sealed",
            reason=f"manifest:{digest}",
            correlation_id=current_correlation_id() or uuid.uuid4(),
        )
    )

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
            "excluded_ineligible_state": excluded_ineligible_state,
            "excluded_rights": excluded_rights,
            "excluded_version_blocked": excluded_version_blocked,
        },
    )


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
    request_digest = _request_digest(project_id, body, cutoff)
    record = IdempotencyRecord(
        project_id=project_id,
        key=idempotency_key,
        request_digest=request_digest,
        response={},
    )

    async def action() -> dict[str, object]:
        response = await _seal_snapshot(
            store=store,
            project_id=project_id,
            actor=actor,
            body=body,
            cutoff=cutoff,
        )
        return response.model_dump(mode="json")

    stored = await store.idempotency.run_once(record, action)
    return SnapshotResponse.model_validate(stored)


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
