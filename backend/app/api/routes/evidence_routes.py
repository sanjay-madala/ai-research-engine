"""Evidence routes: work timeline, claim evidence and relation adjudication.

Registration (orchestrator adds one line to ``app/api/router.py``)::

    from app.api.routes import evidence_routes
    api_router.include_router(evidence_routes.router)

Paths are project-scoped under ``/v1/projects/{project_id}`` (API contract).
Adjudication records the verdict, reason and evidence, appends an audit event
and returns the dependants made stale by the verdict. It is role-checked and
idempotent per ``Idempotency-Key``.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import uuid
from dataclasses import asdict
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.api.deps import (
    get_actor,
    get_expected_revision,
    get_idempotency_key,
    get_role,
    get_store,
    require_role,
)
from app.domain.errors import Conflict, DomainError, InvalidScientificInput, RevisionConflict
from app.domain.types import (
    AuditEvent,
    MutableRecord,
    Provenance,
    Relation,
    RelationPredicate,
    RelationStatus,
    Role,
    utc_now,
)
from app.lineage.classify import ClaimView, compare_versions
from app.lineage.dependencies import propagate_correction
from app.shared.idempotency import IdempotencyRecord
from app.store.base import Repository, Store

router = APIRouter(tags=["evidence"])

ADJUDICATION_ROLES = frozenset(
    {Role.RESEARCH_DIRECTOR, Role.CURATOR, Role.INDEPENDENT_EVALUATOR}
)
FINAL_VERDICTS = frozenset(
    {RelationStatus.VERIFIED, RelationStatus.DISPUTED, RelationStatus.REJECTED}
)
_DEPENDENCY_PREDICATES = frozenset(
    {RelationPredicate.DEPENDS_ON, RelationPredicate.DERIVED_FROM, RelationPredicate.SUPERSEDES}
)
_OPPOSING_PREDICATES = frozenset({RelationPredicate.CHALLENGES, RelationPredicate.CONTRADICTS})


class NotFound(DomainError):
    status_code = 404


class AdjudicationRequest(BaseModel):
    verdict: RelationStatus
    reason: str = Field(min_length=1)
    evidence_ids: tuple[uuid.UUID, ...] = ()


async def _list_all[T: MutableRecord](repo: Repository[T], project_id: uuid.UUID) -> list[T]:
    items: list[T] = []
    cursor: str | None = None
    while True:
        page, cursor = await repo.list(project_id, cursor=cursor, limit=100)
        items.extend(page)
        if cursor is None:
            return items


async def _get_or_404[T: MutableRecord](
    repo: Repository[T], project_id: uuid.UUID, record_id: uuid.UUID, entity: str
) -> T:
    record = await repo.get(project_id, record_id)
    if record is None:
        raise NotFound("not_found", f"{entity} {record_id} does not exist", field=entity)
    return record


def _version_order(version: Any) -> tuple[bool, datetime, datetime, str]:
    return (
        version.public_time is None,
        version.public_time or version.created_at,
        version.created_at,
        str(version.id),
    )


@router.get("/projects/{project_id}/works/{work_id}/timeline")
async def work_timeline(
    project_id: uuid.UUID,
    work_id: uuid.UUID,
    actor: Annotated[str, Depends(get_actor)],
    role: Annotated[Role, Depends(get_role)],
    store: Annotated[Store, Depends(get_store)],
) -> dict[str, Any]:
    await _get_or_404(store.works, project_id, work_id, "work")
    versions = sorted(
        (version for version in await _list_all(store.versions, project_id) if version.work_id == work_id),
        key=_version_order,
    )
    version_ids = {version.id for version in versions}
    claims = [claim for claim in await _list_all(store.claims, project_id) if claim.version_id in version_ids]
    claims_by_version: dict[uuid.UUID, list[ClaimView]] = {
        version.id: [
            ClaimView.from_claim(claim) for claim in claims if claim.version_id == version.id
        ]
        for version in versions
    }
    differences: list[dict[str, Any]] = []
    for older, newer in itertools.pairwise(versions):
        report = compare_versions(claims_by_version[older.id], claims_by_version[newer.id])
        for difference in report.differences:
            differences.append(
                {
                    **asdict(difference),
                    "earlier_version_id": older.id,
                    "later_version_id": newer.id,
                }
            )
    return {"work_id": work_id, "versions": versions, "claim_differences": differences}


@router.get("/projects/{project_id}/claims/{claim_id}/evidence")
async def claim_evidence(
    project_id: uuid.UUID,
    claim_id: uuid.UUID,
    actor: Annotated[str, Depends(get_actor)],
    role: Annotated[Role, Depends(get_role)],
    store: Annotated[Store, Depends(get_store)],
) -> dict[str, Any]:
    claim = await _get_or_404(store.claims, project_id, claim_id, "claim")
    spans = {span.id: span for span in await _list_all(store.evidence_spans, project_id)}
    objections = [
        criticism
        for criticism in await _list_all(store.criticisms, project_id)
        if claim_id in criticism.claim_ids
    ]
    supporting = [spans[span_id] for span_id in claim.evidence_ids if span_id in spans]
    opposing_ids = {span_id for criticism in objections for span_id in criticism.evidence_ids}
    for relation in await _list_all(store.relations, project_id):
        if relation.object_id == claim_id and relation.predicate in _OPPOSING_PREDICATES:
            opposing_ids.update(relation.opposing_span_ids)
    opposing = [spans[span_id] for span_id in sorted(opposing_ids, key=str) if span_id in spans]
    return {
        "claim": claim,
        "supporting": supporting,
        "opposing": opposing,
        "objections": objections,
    }


def _staleness_seeds(relation: Relation) -> set[uuid.UUID]:
    if relation.predicate in _DEPENDENCY_PREDICATES:
        return {relation.subject_id}
    return {relation.object_id}


@router.post("/projects/{project_id}/relations/{relation_id}/adjudications")
async def adjudicate_relation(
    project_id: uuid.UUID,
    relation_id: uuid.UUID,
    body: AdjudicationRequest,
    actor: Annotated[str, Depends(get_actor)],
    role: Annotated[Role, Depends(get_role)],
    idempotency_key: Annotated[str, Depends(get_idempotency_key)],
    expected_revision: Annotated[int, Depends(get_expected_revision)],
    store: Annotated[Store, Depends(get_store)],
) -> dict[str, Any]:
    require_role(role, ADJUDICATION_ROLES)
    if body.verdict not in FINAL_VERDICTS:
        raise InvalidScientificInput(
            "invalid_verdict", "verdict must be verified, disputed or rejected", field="verdict"
        )
    request_digest = hashlib.sha256(
        json.dumps(
            {
                "relation_id": str(relation_id),
                "body": body.model_dump(mode="json"),
                "actor": actor,
                "expected_revision": expected_revision,
            },
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()
    cached = await store.idempotency.get(project_id, idempotency_key)
    if cached is not None:
        if cached.request_digest != request_digest:
            raise Conflict(
                "idempotency_conflict",
                "Idempotency-Key was already used with a different request",
                field="Idempotency-Key",
            )
        return cached.response

    relation = await _get_or_404(store.relations, project_id, relation_id, "relation")
    if relation.revision != expected_revision:
        raise RevisionConflict("Relation", expected_revision, relation.revision)

    supporting = relation.supporting_span_ids
    opposing = relation.opposing_span_ids
    if body.verdict == RelationStatus.VERIFIED:
        supporting = tuple(dict.fromkeys((*supporting, *body.evidence_ids)))
    elif body.verdict == RelationStatus.REJECTED:
        opposing = tuple(dict.fromkeys((*opposing, *body.evidence_ids)))
    else:
        supporting = tuple(dict.fromkeys((*supporting, *body.evidence_ids)))
        opposing = tuple(dict.fromkeys((*opposing, *body.evidence_ids)))
    updated = relation.model_copy(
        update={
            "status": body.verdict,
            "verifier": actor,
            "supporting_span_ids": supporting,
            "opposing_span_ids": opposing,
            "revision": relation.revision + 1,
            "updated_at": utc_now(),
        }
    )
    await store.relations.update(updated, expected_revision)
    await store.audit.append(
        AuditEvent(
            project_id=project_id,
            actor=actor,
            provenance=Provenance(source="api"),
            entity_type="relation",
            entity_id=relation.id,
            prior_revision=relation.revision,
            operation="adjudicate",
            reason=body.reason,
            correlation_id=uuid.uuid5(
                uuid.NAMESPACE_URL, f"{project_id}:{relation_id}:{idempotency_key}"
            ),
        )
    )

    stale: list[dict[str, Any]] = []
    if body.verdict != RelationStatus.VERIFIED:
        all_relations = await _list_all(store.relations, project_id)
        report = propagate_correction(all_relations, _staleness_seeds(relation))
        stale = [
            {"id": str(decision.node_id), "depth": decision.depth, "reason": decision.reason}
            for decision in report.reopened
        ]

    response: dict[str, Any] = {
        "relation": updated.model_dump(mode="json"),
        "stale_dependants": stale,
    }
    await store.idempotency.put(
        IdempotencyRecord(
            project_id=project_id,
            key=idempotency_key,
            request_digest=request_digest,
            response=response,
        )
    )
    return response
