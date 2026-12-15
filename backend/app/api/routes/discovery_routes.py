"""Discovery and protocol routes (docs/contracts/api-contract.md, Task D).

Paths are written under ``/projects/{project_id}`` so the orchestrator only
needs ``api_router.include_router(discovery_routes.router)`` next to the
existing ``/v1`` prefix. Mutations check roles and honour Idempotency-Key.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from enum import StrEnum
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Query
from pydantic import BaseModel, ValidationError

from app.api.deps import (
    get_actor,
    get_idempotency_key,
    get_role,
    get_store,
    require_role,
)
from app.discovery.dispositions import plan_disposition
from app.discovery.errors import NotFound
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
from app.domain.errors import BudgetConflict, Conflict, InvalidScientificInput
from app.domain.types import (
    AuditEvent,
    Candidate,
    CandidateStatus,
    LedgerEntry,
    ProtocolStatus,
    Provenance,
    Role,
    SearchLog,
    StrategyName,
    utc_now,
)
from app.shared.idempotency import IdempotencyRecord
from app.store.base import Store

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


def _digest(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()


async def _replay(
    store: Store, project_id: uuid.UUID, key: str, digest: str
) -> dict[str, Any] | None:
    record = await store.idempotency.get(project_id, key)
    if record is None:
        return None
    if record.request_digest != digest:
        raise Conflict(
            "idempotency_mismatch",
            "Idempotency-Key was reused with a different request",
            field="Idempotency-Key",
        )
    return record.response


async def _remember(
    store: Store, project_id: uuid.UUID, key: str, digest: str, response: dict[str, Any]
) -> None:
    await store.idempotency.put(
        IdempotencyRecord(
            project_id=project_id, key=key, request_digest=digest, response=response
        )
    )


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


def _run_response(log: SearchLog) -> dict[str, Any]:
    return {
        "job_id": str(log.id),
        "status": "queued",
        "status_url": f"/v1/projects/{log.project_id}/discovery-runs/{log.id}",
        "token_forecast": int(log.filters["token_forecast"]),
        "reserved_usd": float(log.filters["reserved_usd"]),
    }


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
    digest = _digest(body)
    replay = await _replay(store, project_id, idempotency_key, digest)
    if replay is not None:
        return replay
    snapshot = await store.snapshots.get(project_id, request.snapshot_id)
    if snapshot is None:
        raise NotFound("snapshot not found", field="snapshot_id")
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
    job_id = uuid.uuid5(
        uuid.NAMESPACE_URL, f"discovery-job:{project_id}:{idempotency_key}"
    )
    existing = await store.search_logs.get(project_id, job_id)
    if existing is not None:
        response = _run_response(existing)
        await _remember(store, project_id, idempotency_key, digest, response)
        return response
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
            "token_forecast": str(tokens),
            "reserved_usd": str(reserved),
        },
        searched_at=utc_now(),
    )
    try:
        await store.search_logs.create(search_log)
    except Conflict:
        stored = await store.search_logs.get(project_id, job_id)
        if stored is None:
            raise
        response = _run_response(stored)
        await _remember(store, project_id, idempotency_key, digest, response)
        return response
    except Exception:
        await store.ledger.release(reservation_id)
        raise
    response = _run_response(search_log)
    await _remember(store, project_id, idempotency_key, digest, response)
    return response


async def _all_candidates(store: Store, project_id: uuid.UUID) -> list[Candidate]:
    items: list[Candidate] = []
    cursor: str | None = None
    while True:
        page, cursor = await store.candidates.list(project_id, cursor, 200)
        items.extend(page)
        if cursor is None:
            return items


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
    try:
        start = int(cursor) if cursor else 0
    except ValueError:
        raise InvalidScientificInput("invalid_filter", "cursor is not valid", field="cursor") from None
    if min_score is not None and min_score < 0:
        raise InvalidScientificInput("invalid_filter", "min_score must be non-negative", field="min_score")
    filtered = [
        c
        for c in await _all_candidates(store, project_id)
        if (status_filter is None or c.status is status_filter)
        and (strategy_filter is None or c.strategy is strategy_filter)
        and (min_score is None or (c.score is not None and c.score >= min_score))
        and (snapshot_id is None or c.snapshot_id == snapshot_id)
    ]
    filtered.sort(key=lambda c: (c.score is None, -(c.score or 0.0), str(c.id)))
    page = filtered[start : start + limit]
    next_cursor = str(start + limit) if start + limit < len(filtered) else None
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
) -> dict[str, Any]:
    require_role(role, DISPOSITION_ROLES)
    digest = _digest(body)
    replay = await _replay(store, project_id, idempotency_key, digest)
    if replay is not None:
        return replay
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
        raise InvalidScientificInput("invalid_disposition", "reason is required", field="reason")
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
        raise NotFound("candidate not found", field="candidate_id")
    plan = plan_disposition(
        candidate, decision, reason, tuple(parsed_comparisons), actor
    )
    await store.candidates.update(plan.candidate, expected_revision=candidate.revision)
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
    response: dict[str, Any] = {
        "candidate": plan.candidate.model_dump(mode="json"),
        "routed_to": plan.routed_to,
    }
    await _remember(store, project_id, idempotency_key, digest, response)
    return response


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
    digest = _digest(body)
    replay = await _replay(store, project_id, idempotency_key, digest)
    if replay is not None:
        return replay
    request = _parse(ProtocolDraftRequest, body)
    draft = draft_protocol(request, project_id=project_id, actor=actor)
    await store.protocols.create(draft.protocol)
    if draft.validation_issues:
        await store.audit.append(
            AuditEvent(
                project_id=project_id,
                actor=actor,
                provenance=Provenance(source="api.protocols"),
                entity_type="protocol",
                entity_id=draft.protocol.id,
                prior_revision=draft.protocol.revision,
                operation="protocol.validation_issues",
                reason=json.dumps(
                    [issue.model_dump(mode="json") for issue in draft.validation_issues]
                ),
                correlation_id=uuid.uuid5(uuid.NAMESPACE_URL, idempotency_key),
            )
        )
    response: dict[str, Any] = {
        "protocol": draft.protocol.model_dump(mode="json"),
        "validation_issues": [issue.model_dump(mode="json") for issue in draft.validation_issues],
    }
    await _remember(store, project_id, idempotency_key, digest, response)
    return response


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
) -> dict[str, Any]:
    require_role(role, PROTOCOL_REGISTER_ROLES)
    digest = _digest(body)
    replay = await _replay(store, project_id, idempotency_key, digest)
    if replay is not None:
        return replay
    request = _parse(ProtocolRegistrationRequest, body)
    protocol = await store.protocols.get(project_id, protocol_id)
    if protocol is None:
        raise NotFound("protocol not found", field="protocol_id")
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
        await store.protocols.update(plan.protocol, expected_revision=protocol.revision)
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
    response: dict[str, Any] = {
        "protocol": plan.protocol.model_dump(mode="json"),
        "registered_at": plan.registered_at.isoformat(),
    }
    await _remember(store, project_id, idempotency_key, digest, response)
    return response
