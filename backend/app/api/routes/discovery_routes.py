"""Discovery and protocol routes (docs/contracts/api-contract.md, Task D).

Paths are written under ``/projects/{project_id}`` so the orchestrator only
needs ``api_router.include_router(discovery_routes.router)`` next to the
existing ``/v1`` prefix. Mutations check roles, honour Idempotency-Key through
the shared atomic ``run_once`` claim, and updates require If-Match-Revision.
Replay snapshots are sealed before a run and every record the pipeline reads is
checked by the replay guard.
"""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Query
from pydantic import BaseModel, ValidationError

from app.api.deps import (
    get_actor,
    get_expected_revision,
    get_idempotency_key,
    get_role,
    get_store,
    require_role,
)
from app.discovery.dispositions import plan_disposition
from app.discovery.pipeline import run_pipeline
from app.discovery.protocols import (
    ProtocolDraftRequest,
    ProtocolRegistrationRequest,
    draft_protocol,
    plan_registration,
)
from app.discovery.runs import (
    TOKEN_PRICE_USD,
    DiscoveryRunRequest,
    forecast_tokens,
    forecast_usd,
    validate_run_request,
)
from app.domain.errors import (
    BudgetConflict,
    Conflict,
    InvalidScientificInput,
    NotFound,
    RevisionConflict,
)
from app.domain.types import (
    AuditEvent,
    Candidate,
    CandidateStatus,
    Claim,
    Criticism,
    LedgerEntry,
    MutableRecord,
    ProtocolStatus,
    Provenance,
    Role,
    SearchLog,
    Snapshot,
    StrategyName,
    utc_now,
)
from app.shared.idempotency import IdempotencyRecord, canonical_request_digest
from app.store.base import Repository, Store
from app.store.replay_guard import ReplayViolation, assert_permitted

router = APIRouter(tags=["discovery"])

DISCOVERY_RUN_ROLES = frozenset({Role.RESEARCH_DIRECTOR, Role.SCIENTIST})
DISPOSITION_ROLES = frozenset({Role.RESEARCH_DIRECTOR, Role.SCIENTIST})
PROTOCOL_DRAFT_ROLES = frozenset(
    {Role.RESEARCH_DIRECTOR, Role.SCIENTIST, Role.RESEARCH_ENGINEER}
)
PROTOCOL_REGISTER_ROLES = frozenset({Role.RESEARCH_DIRECTOR})

DISPOSITION_STATUSES = frozenset(
    {
        CandidateStatus.SHORTLISTED,
        CandidateStatus.DUPLICATE,
        CandidateStatus.ALREADY_ADDRESSED,
        CandidateStatus.INFEASIBLE,
        CandidateStatus.UNSUPPORTED,
        CandidateStatus.DEFERRED,
        CandidateStatus.PROTOCOL_READY,
    }
)

BodyDict = Annotated[dict[str, Any], Body()]
ActorDep = Annotated[str, Depends(get_actor)]
RoleDep = Annotated[Role, Depends(get_role)]
StoreDep = Annotated[Store, Depends(get_store)]
IdempotencyKeyDep = Annotated[str, Depends(get_idempotency_key)]
ExpectedRevisionDep = Annotated[int, Depends(get_expected_revision)]


def _parse[T: BaseModel](model: type[T], body: dict[str, Any]) -> T:
    try:
        return model.model_validate(body)
    except ValidationError as exc:
        first = exc.errors()[0]
        field = ".".join(str(part) for part in first["loc"]) or None
        raise InvalidScientificInput("invalid_request", str(first["msg"]), field=field) from exc


def _enum_filter[E: StrEnum](value: str | None, enum_type: type[E], field: str) -> E | None:
    if value is None:
        return None
    try:
        return enum_type(value)
    except ValueError:
        raise InvalidScientificInput(
            "invalid_filter", f"unknown {field} '{value}'", field=field
        ) from None


async def _all[R: MutableRecord](repository: Repository[R], project_id: uuid.UUID) -> list[R]:
    items: list[R] = []
    cursor: str | None = None
    while True:
        page, cursor = await repository.list(project_id, cursor, 200)
        items.extend(page)
        if cursor is None:
            return items


def _permitted(snapshot: Snapshot, record: MutableRecord) -> bool:
    """A sealed snapshot is the replay boundary; anything outside it is hidden."""
    if snapshot.sealed_at is None:
        return True
    try:
        assert_permitted(snapshot, record)
    except ReplayViolation:
        return False
    return True


async def _permission_context(
    store: Store, project_id: uuid.UUID
) -> tuple[
    Mapping[uuid.UUID, Snapshot],
    Mapping[uuid.UUID, Claim],
    Mapping[uuid.UUID, Criticism],
]:
    """One batched load per record type for a whole page (no per-candidate reads)."""
    snapshots = {record.id: record for record in await _all(store.snapshots, project_id)}
    claims = {record.id: record for record in await _all(store.claims, project_id)}
    criticisms = {record.id: record for record in await _all(store.criticisms, project_id)}
    return snapshots, claims, criticisms


def _candidate_is_permitted(
    candidate: Candidate,
    snapshots: Mapping[uuid.UUID, Snapshot],
    claims: Mapping[uuid.UUID, Claim],
    criticisms: Mapping[uuid.UUID, Criticism],
) -> bool:
    snapshot = snapshots.get(candidate.snapshot_id)
    if snapshot is None:
        return False
    if snapshot.sealed_at is None:
        return True
    for claim_id in candidate.source_claim_ids:
        claim = claims.get(claim_id)
        if claim is None or not _permitted(snapshot, claim):
            return False
    for objection_id in candidate.objection_ids:
        criticism = criticisms.get(objection_id)
        if criticism is None or not _permitted(snapshot, criticism):
            return False
    return True


def _sort_key(candidate: Candidate) -> tuple[bool, float, str]:
    return (candidate.score is None, -(candidate.score or 0.0), str(candidate.id))


def _encode_cursor(key: tuple[bool, float, str]) -> str:
    raw = json.dumps(list(key), separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_cursor(cursor: str) -> tuple[bool, float, str]:
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        loaded = json.loads(base64.urlsafe_b64decode(padded))
        return (bool(loaded[0]), float(loaded[1]), str(loaded[2]))
    except (ValueError, IndexError, TypeError):
        raise InvalidScientificInput(
            "invalid_filter", "cursor is not valid", field="cursor"
        ) from None


def _run_response(log: SearchLog) -> dict[str, Any]:
    return {
        "job_id": str(log.id),
        "status": "queued",
        "status_url": f"/v1/projects/{log.project_id}/discovery-runs/{log.id}",
        "token_forecast": int(log.filters["token_forecast"]),
        "reserved_usd": float(log.filters["reserved_usd"]),
    }


async def _execute_discovery_run(
    project_id: uuid.UUID,
    request: DiscoveryRunRequest,
    actor: str,
    idempotency_key: str,
    store: Store,
) -> dict[str, Any]:
    snapshot = await store.snapshots.get(project_id, request.snapshot_id)
    if snapshot is None:
        raise NotFound("snapshot", request.snapshot_id)
    validate_run_request(request, snapshot)
    tokens = forecast_tokens(request)
    reserved = forecast_usd(request)
    if reserved > request.max_cost_usd:
        raise BudgetConflict(
            f"token forecast ${reserved:.6f} exceeds max_cost_usd ${request.max_cost_usd:.2f}"
        )
    reservation_id = uuid.uuid5(
        uuid.NAMESPACE_URL, f"discovery-run:{project_id}:{idempotency_key}"
    )
    job_id = uuid.uuid5(uuid.NAMESPACE_URL, f"discovery-job:{project_id}:{idempotency_key}")
    existing = await store.search_logs.get(project_id, job_id)
    if existing is not None:
        return _run_response(existing)
    try:
        await store.ledger.reserve(
            LedgerEntry(
                project_id=project_id,
                actor=actor,
                provenance=Provenance(source="api.discovery-runs"),
                reservation_id=reservation_id,
                currency="USD",
                resource="model_tokens",
                quantity=float(tokens),
                rate_version=f"usd-per-token-v1={TOKEN_PRICE_USD}",
                event_key=f"discovery-run:{project_id}:{idempotency_key}",
            )
        )
    except BudgetConflict:
        raise
    except Conflict:
        pass  # a concurrent retry already reserved this deterministic event
    try:
        outcome = await run_pipeline(
            project_id=project_id,
            snapshot=snapshot,
            claims=tuple(
                r for r in await _all(store.claims, project_id) if _permitted(snapshot, r)
            ),
            criticisms=tuple(
                r for r in await _all(store.criticisms, project_id) if _permitted(snapshot, r)
            ),
            mechanisms=tuple(
                r for r in await _all(store.mechanisms, project_id) if _permitted(snapshot, r)
            ),
            works=tuple(
                r for r in await _all(store.works, project_id) if _permitted(snapshot, r)
            ),
            actor=actor,
            limit=request.limit,
            max_cost_usd=request.max_cost_usd,
            strategies=frozenset(request.strategies),
        )
        for candidate in outcome.candidates:
            try:
                await store.candidates.create(candidate)
            except Conflict:
                pass  # deterministic candidate IDs: a replay already persisted it
        search_log = SearchLog(
            id=job_id,
            project_id=project_id,
            actor=actor,
            provenance=Provenance(source="api.discovery-runs"),
            query=",".join(s.value for s in request.strategies),
            source="discovery",
            filters={
                "snapshot_id": str(request.snapshot_id),
                "mode": request.mode.value,
                "arm": request.arm.value,
                "model_policy": request.model_policy,
                "seed": str(request.seed),
                "strategies_requested": ",".join(s.value for s in request.strategies),
                "strategies_honoured": ",".join(
                    s.value for s in outcome.strategies_honoured
                ),
                "token_forecast": str(tokens),
                "reserved_usd": str(reserved),
                "candidates": str(len(outcome.candidates)),
            },
            searched_at=utc_now(),
        )
        try:
            await store.search_logs.create(search_log)
        except Conflict:
            stored = await store.search_logs.get(project_id, job_id)
            if stored is None:
                raise
            return _run_response(stored)
    except Exception:
        await store.ledger.release(reservation_id)
        raise
    return _run_response(search_log)


@router.post("/projects/{project_id}/discovery-runs", status_code=202)
async def create_discovery_run(
    project_id: uuid.UUID,
    body: BodyDict,
    actor: ActorDep,
    role: RoleDep,
    store: StoreDep,
    idempotency_key: IdempotencyKeyDep,
) -> dict[str, Any]:
    require_role(role, DISCOVERY_RUN_ROLES)
    request = _parse(DiscoveryRunRequest, body)
    record = IdempotencyRecord(
        project_id=project_id,
        key=idempotency_key,
        request_digest=canonical_request_digest({"actor": actor, "body": body}),
        response={},
    )

    async def action(*_: object) -> dict[str, object]:
        return await _execute_discovery_run(project_id, request, actor, idempotency_key, store)

    return dict(await store.idempotency.run_once(record, action))


@router.get("/projects/{project_id}/candidates")
async def list_candidates(
    project_id: uuid.UUID,
    actor: ActorDep,
    role: RoleDep,
    store: StoreDep,
    status: Annotated[str | None, Query()] = None,
    strategy: Annotated[str | None, Query()] = None,
    min_score: Annotated[float | None, Query()] = None,
    snapshot_id: Annotated[uuid.UUID | None, Query()] = None,
    cursor: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query()] = 50,
) -> dict[str, Any]:
    status_filter = _enum_filter(status, CandidateStatus, "status")
    strategy_filter = _enum_filter(strategy, StrategyName, "strategy")
    if limit < 1 or limit > 200:
        raise InvalidScientificInput("invalid_filter", "limit must be between 1 and 200", field="limit")
    if min_score is not None and min_score < 0:
        raise InvalidScientificInput("invalid_filter", "min_score must be non-negative", field="min_score")
    after = _decode_cursor(cursor) if cursor else None
    matching = [
        c
        for c in await _all(store.candidates, project_id)
        if (status_filter is None or c.status is status_filter)
        and (strategy_filter is None or c.strategy is strategy_filter)
        and (min_score is None or (c.score is not None and c.score >= min_score))
        and (snapshot_id is None or c.snapshot_id == snapshot_id)
        and (after is None or _sort_key(c) > after)
    ]
    matching.sort(key=_sort_key)
    if matching:
        snapshots, claims, criticisms = await _permission_context(store, project_id)
        permitted = [
            c for c in matching if _candidate_is_permitted(c, snapshots, claims, criticisms)
        ]
    else:
        permitted = []
    page = permitted[:limit]
    next_cursor = _encode_cursor(_sort_key(page[-1])) if len(permitted) > limit else None
    page_snapshots = {c.snapshot_id for c in page}
    if snapshot_id is not None:
        resolved_snapshot: uuid.UUID | None = snapshot_id
    elif len(page_snapshots) == 1:
        resolved_snapshot = page_snapshots.pop()
    else:
        resolved_snapshot = None
    return {
        "items": [c.model_dump(mode="json") for c in page],
        "next_cursor": next_cursor,
        "snapshot_id": str(resolved_snapshot) if resolved_snapshot else None,
    }


@router.post("/projects/{project_id}/candidates/{candidate_id}/dispositions")
async def dispose_candidate(
    project_id: uuid.UUID,
    candidate_id: uuid.UUID,
    body: BodyDict,
    actor: ActorDep,
    role: RoleDep,
    store: StoreDep,
    idempotency_key: IdempotencyKeyDep,
    expected_revision: ExpectedRevisionDep,
) -> dict[str, Any]:
    require_role(role, DISPOSITION_ROLES)
    record = IdempotencyRecord(
        project_id=project_id,
        key=idempotency_key,
        request_digest=canonical_request_digest(
            {
                "candidate_id": str(candidate_id),
                "body": body,
                "actor": actor,
                "expected_revision": expected_revision,
            }
        ),
        response={},
    )

    async def dispose() -> dict[str, object]:
        raw_decision = body.get("decision")
        if not isinstance(raw_decision, str):
            raise InvalidScientificInput(
                "invalid_disposition", "decision is required", field="decision"
            )
        try:
            decision = CandidateStatus(raw_decision)
        except ValueError:
            raise InvalidScientificInput(
                "invalid_disposition", f"unknown decision '{raw_decision}'", field="decision"
            ) from None
        if decision not in DISPOSITION_STATUSES:
            raise InvalidScientificInput(
                "invalid_disposition",
                f"'{decision.value}' is not a disposition",
                field="decision",
            )
        reason = body.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            raise InvalidScientificInput(
                "invalid_disposition", "reason is required", field="reason"
            )
        comparison_ids = body.get("comparison_ids") or []
        if not isinstance(comparison_ids, list):
            raise InvalidScientificInput(
                "invalid_disposition", "comparison_ids must be a list", field="comparison_ids"
            )
        parsed_comparisons: list[uuid.UUID] = []
        for comparison in comparison_ids:
            try:
                parsed_comparisons.append(uuid.UUID(str(comparison)))
            except ValueError:
                raise InvalidScientificInput(
                    "invalid_disposition",
                    f"'{comparison}' is not a valid ID",
                    field="comparison_ids",
                ) from None
        candidate = await store.candidates.get(project_id, candidate_id)
        if candidate is None:
            raise NotFound("candidate", candidate_id)
        if candidate.revision != expected_revision:
            raise RevisionConflict("Candidate", expected_revision, candidate.revision)
        plan = plan_disposition(candidate, decision, reason, tuple(parsed_comparisons), actor)
        await store.candidates.update(plan.candidate, expected_revision)
        await store.audit.append(
            AuditEvent(
                project_id=project_id,
                actor=actor,
                provenance=Provenance(source="api.dispositions"),
                entity_type="candidate",
                entity_id=candidate.id,
                prior_revision=plan.transition.previous_revision,
                operation=f"disposition:{decision.value}",
                reason=f"{reason} | transition={plan.transition.model_dump_json()}",
                correlation_id=uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key),
            )
        )
        return {
            "candidate": plan.candidate.model_dump(mode="json"),
            "routed_to": plan.routed_to,
        }

    return dict(await store.idempotency.run_once(record, dispose))


@router.post("/projects/{project_id}/protocols", status_code=201)
async def create_protocol(
    project_id: uuid.UUID,
    body: BodyDict,
    actor: ActorDep,
    role: RoleDep,
    store: StoreDep,
    idempotency_key: IdempotencyKeyDep,
) -> dict[str, Any]:
    require_role(role, PROTOCOL_DRAFT_ROLES)
    request = _parse(ProtocolDraftRequest, body)
    record = IdempotencyRecord(
        project_id=project_id,
        key=idempotency_key,
        request_digest=canonical_request_digest({"actor": actor, "body": body}),
        response={},
    )

    async def draft() -> dict[str, object]:
        protocol_draft = draft_protocol(request, project_id=project_id, actor=actor)
        await store.protocols.create(protocol_draft.protocol)
        if protocol_draft.validation_issues:
            await store.audit.append(
                AuditEvent(
                    project_id=project_id,
                    actor=actor,
                    provenance=Provenance(source="api.protocols"),
                    entity_type="protocol",
                    entity_id=protocol_draft.protocol.id,
                    prior_revision=protocol_draft.protocol.revision,
                    operation="protocol.validation_issues",
                    reason=json.dumps(
                        [
                            issue.model_dump(mode="json")
                            for issue in protocol_draft.validation_issues
                        ]
                    ),
                    correlation_id=uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key),
                )
            )
        return {
            "protocol": protocol_draft.protocol.model_dump(mode="json"),
            "validation_issues": [
                issue.model_dump(mode="json") for issue in protocol_draft.validation_issues
            ],
        }

    return dict(await store.idempotency.run_once(record, draft))


async def _outstanding_issues(
    store: Store, project_id: uuid.UUID, protocol_id: uuid.UUID
) -> list[dict[str, Any]]:
    events = await store.audit.list_for(project_id, protocol_id)
    recorded = [
        json.loads(event.reason)
        for event in events
        if event.operation == "protocol.validation_issues"
    ]
    return recorded[-1] if recorded else []


@router.post("/projects/{project_id}/protocols/{protocol_id}/register")
async def register_protocol(
    project_id: uuid.UUID,
    protocol_id: uuid.UUID,
    body: BodyDict,
    actor: ActorDep,
    role: RoleDep,
    store: StoreDep,
    idempotency_key: IdempotencyKeyDep,
    expected_revision: ExpectedRevisionDep,
) -> dict[str, Any]:
    require_role(role, PROTOCOL_REGISTER_ROLES)
    request = _parse(ProtocolRegistrationRequest, body)
    record = IdempotencyRecord(
        project_id=project_id,
        key=idempotency_key,
        request_digest=canonical_request_digest(
            {
                "protocol_id": str(protocol_id),
                "body": body,
                "actor": actor,
                "expected_revision": expected_revision,
            }
        ),
        response={},
    )

    async def register() -> dict[str, object]:
        protocol = await store.protocols.get(project_id, protocol_id)
        if protocol is None:
            raise NotFound("protocol", protocol_id)
        if protocol.status is ProtocolStatus.DRAFT:
            outstanding = await _outstanding_issues(store, project_id, protocol.id)
            if outstanding:
                fields = ", ".join(issue["field"] for issue in outstanding)
                raise InvalidScientificInput(
                    "protocol_incomplete",
                    f"outstanding required fields: {fields}",
                    field=outstanding[0]["field"],
                )
        plan = plan_registration(protocol, request)
        if not plan.idempotent:
            if protocol.revision != expected_revision:
                raise RevisionConflict("Protocol", expected_revision, protocol.revision)
            await store.protocols.update(plan.protocol, expected_revision)
            await store.audit.append(
                AuditEvent(
                    project_id=project_id,
                    actor=actor,
                    provenance=Provenance(source="api.protocols.register"),
                    entity_type="protocol",
                    entity_id=protocol.id,
                    prior_revision=protocol.revision,
                    operation="register",
                    reason=f"registered with ceiling {request.authorized_ceiling_usd}",
                    correlation_id=uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key),
                )
            )
        return {
            "protocol": plan.protocol.model_dump(mode="json"),
            "registered_at": plan.registered_at.isoformat(),
        }

    return dict(await store.idempotency.run_once(record, register))
