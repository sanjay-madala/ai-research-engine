"""Evidence routes: work timeline, claim evidence and relation adjudication.

Registration (orchestrator adds one line to ``app/api/router.py``)::

    from app.api.routes import evidence_routes
    api_router.include_router(evidence_routes.router)

Paths are project-scoped under ``/v1/projects/{project_id}`` (API contract).
Claim evidence returns the claim's spans, objections, the official venue
decision verbatim (never normalized), author replies kept apart from reviewer
objections, and one claim-level difference per related version (R12).
Adjudication records the verdict, reason and evidence, appends an audit event
and returns the dependants made stale by the verdict. It is role-checked and
idempotent per ``Idempotency-Key``.
"""

from __future__ import annotations

import itertools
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
from app.domain.errors import InvalidScientificInput, NotFound, RevisionConflict
from app.domain.types import (
    AuditEvent,
    Claim,
    DecisionCategory,
    MutableRecord,
    Provenance,
    Relation,
    RelationPredicate,
    RelationStatus,
    Role,
    Snapshot,
    Version,
    VersionClaimStatus,
    VersionDifference,
    utc_now,
)
from app.lineage.classify import ClaimDifference, ClaimView, compare_versions
from app.lineage.dependencies import propagate_correction
from app.shared.idempotency import IdempotencyRecord, canonical_request_digest
from app.store.base import Repository, Store
from app.store.replay_guard import ReplayViolation, assert_permitted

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
        raise NotFound(entity, record_id)
    return record


async def _resolve_snapshot(
    store: Store, project_id: uuid.UUID, snapshot_id: uuid.UUID | None
) -> Snapshot | None:
    if snapshot_id is None:
        return None
    snapshot = await store.snapshots.get(project_id, snapshot_id)
    if snapshot is None:
        raise NotFound("snapshot", snapshot_id)
    if snapshot.sealed_at is None:
        raise ReplayViolation(
            "snapshot_unsealed", "replay requires a sealed snapshot", field="snapshot_id"
        )
    return snapshot


def _permitted(snapshot: Snapshot | None, record: MutableRecord) -> bool:
    """A sealed snapshot is the replay boundary; anything outside it is hidden."""
    if snapshot is None:
        return True
    try:
        assert_permitted(snapshot, record)
    except ReplayViolation:
        return False
    return True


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
    snapshot_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    snapshot = await _resolve_snapshot(store, project_id, snapshot_id)
    work = await _get_or_404(store.works, project_id, work_id, "work")
    if not _permitted(snapshot, work):
        raise NotFound("work", work_id)
    versions = sorted(
        (
            version
            for version in await _list_all(store.versions, project_id)
            if version.work_id == work_id and _permitted(snapshot, version)
        ),
        key=_version_order,
    )
    version_ids = {version.id for version in versions}
    claims = [
        claim
        for claim in await _list_all(store.claims, project_id)
        if claim.version_id in version_ids and _permitted(snapshot, claim)
    ]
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
    snapshot_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    snapshot = await _resolve_snapshot(store, project_id, snapshot_id)
    claim = await _get_or_404(store.claims, project_id, claim_id, "claim")
    if not _permitted(snapshot, claim):
        raise NotFound("claim", claim_id)
    spans = {
        span.id: span
        for span in await _list_all(store.evidence_spans, project_id)
        if _permitted(snapshot, span)
    }
    criticisms = [
        criticism
        for criticism in await _list_all(store.criticisms, project_id)
        if _permitted(snapshot, criticism)
    ]
    objections = [
        criticism
        for criticism in criticisms
        if claim_id in criticism.claim_ids and criticism.speaker_type != "author"
    ]
    reply_ids = {reply_id for objection in objections for reply_id in objection.response_ids}
    replies = sorted(
        (
            criticism
            for criticism in criticisms
            if criticism.speaker_type == "author"
            and (criticism.id in reply_ids or claim_id in criticism.claim_ids)
        ),
        key=lambda criticism: (criticism.created_at, str(criticism.id)),
    )
    supporting = [spans[span_id] for span_id in claim.evidence_ids if span_id in spans]
    opposing_ids = {span_id for criticism in objections for span_id in criticism.evidence_ids}
    for relation in await _list_all(store.relations, project_id):
        if (
            relation.object_id == claim_id
            and relation.predicate in _OPPOSING_PREDICATES
            and _permitted(snapshot, relation)
        ):
            opposing_ids.update(relation.opposing_span_ids)
    opposing = [spans[span_id] for span_id in sorted(opposing_ids, key=str) if span_id in spans]
    return {
        "claim": claim,
        "supporting": supporting,
        "opposing": opposing,
        "objections": objections,
        "official_decision": await _official_decision(store, project_id, claim, snapshot),
        "replies": replies,
        "version_differences": await _version_differences(store, project_id, claim, snapshot),
    }


async def _official_decision(
    store: Store, project_id: uuid.UUID, claim: Claim, snapshot: Snapshot | None
) -> str | None:
    """The venue decision for the claim's version family, returned verbatim.

    OpenReview imports the forum root and its reply notes (decision,
    meta-review) as separate versions of one work, and the decision lives on a
    reply note. Resolve through every version of the family, preferring the
    claim's own version, then a decision that is not UNKNOWN, then the oldest.
    """
    claim_version = await store.versions.get(project_id, claim.version_id)
    family_ids = {claim.version_id}
    if claim_version is not None:
        family_ids.update(
            version.id
            for version in await _list_all(store.versions, project_id)
            if version.work_id == claim_version.work_id and _permitted(snapshot, version)
        )
    submissions = sorted(
        (
            submission
            for submission in await _list_all(store.submissions, project_id)
            if submission.version_id in family_ids and _permitted(snapshot, submission)
        ),
        key=lambda submission: (
            submission.version_id != claim.version_id,
            submission.normalized_decision == DecisionCategory.UNKNOWN,
            submission.created_at,
            str(submission.id),
        ),
    )
    for submission in submissions:
        if submission.decision_available and submission.original_decision:
            return submission.original_decision
    return None


def _version_label(version: Version) -> str:
    return version.source_revision or str(version.id)[:8]


def _summarize_difference(difference: ClaimDifference, earlier: str, later: str) -> str:
    summary = f"{earlier} -> {later}: {difference.status.value}"
    if difference.remains_open:
        summary += " (remains open)"
    fields = "; ".join(
        f"{field.field}: {field.earlier or '∅'} -> {field.later or '∅'}"
        for field in difference.field_differences
    )
    if fields:
        summary += f"; {fields}"
    return summary


async def _version_differences(
    store: Store, project_id: uuid.UUID, claim: Claim, snapshot: Snapshot | None
) -> list[VersionDifference]:
    claim_version = await store.versions.get(project_id, claim.version_id)
    if claim_version is None:
        return []
    versions = sorted(
        (
            version
            for version in await _list_all(store.versions, project_id)
            if version.work_id == claim_version.work_id and _permitted(snapshot, version)
        ),
        key=_version_order,
    )
    position = {version.id: index for index, version in enumerate(versions)}
    if claim_version.id not in position:
        return []
    all_claims = [
        stored
        for stored in await _list_all(store.claims, project_id)
        if _permitted(snapshot, stored)
    ]
    claims_by_version: dict[uuid.UUID, list[ClaimView]] = {
        version.id: [
            ClaimView.from_claim(stored) for stored in all_claims if stored.version_id == version.id
        ]
        for version in versions
    }
    own = ClaimView.from_claim(claim)
    differences: list[VersionDifference] = []
    for version in versions:
        if version.id == claim.version_id:
            continue
        if position[version.id] > position[claim.version_id]:
            earlier_label, later_label = _version_label(claim_version), _version_label(version)
            report = compare_versions([own], claims_by_version[version.id])
            difference: ClaimDifference | None = report.differences[0]
        else:
            earlier_label, later_label = _version_label(version), _version_label(claim_version)
            report = compare_versions(claims_by_version[version.id], [own])
            difference = next(
                (candidate for candidate in report.differences if candidate.later_claim_id == claim.id),
                None,
            )
        if difference is None:
            differences.append(
                VersionDifference(
                    version_id=version.id,
                    status=VersionClaimStatus.ABSENT,
                    summary=f"the claim is not present in {earlier_label}",
                )
            )
            continue
        differences.append(
            VersionDifference(
                version_id=version.id,
                status=difference.status,
                summary=_summarize_difference(difference, earlier_label, later_label),
            )
        )
    return differences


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
    record = IdempotencyRecord(
        project_id=project_id,
        key=idempotency_key,
        request_digest=canonical_request_digest(
            {
                "relation_id": str(relation_id),
                "body": body.model_dump(mode="json"),
                "actor": actor,
                "expected_revision": expected_revision,
            }
        ),
        response={},
    )

    async def adjudicate() -> dict[str, object]:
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

        return {
            "relation": updated.model_dump(mode="json"),
            "stale_dependants": stale,
        }

    return await store.idempotency.run_once(record, adjudicate)
