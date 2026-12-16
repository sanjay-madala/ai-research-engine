"""Candidate disposition transitions (spec section 3.1).

Closed candidates stay closed: every disposition must be a legal move in the
candidate machine, and each move is captured as a domain ``TransitionRecord``
(actor, previous and new revision, reason, evidence IDs).
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict

from app.domain.errors import InvalidStateTransition
from app.domain.types import Candidate, CandidateStatus, TransitionRecord

CLOSING_STATUSES = frozenset(
    {
        CandidateStatus.DUPLICATE,
        CandidateStatus.ALREADY_ADDRESSED,
        CandidateStatus.INFEASIBLE,
        CandidateStatus.UNSUPPORTED,
    }
)

CANDIDATE_TRANSITIONS: Mapping[CandidateStatus, frozenset[CandidateStatus]] = {
    CandidateStatus.DRAFT: frozenset(CandidateStatus) - {CandidateStatus.DRAFT},
    CandidateStatus.SCREENED: frozenset(CandidateStatus)
    - {CandidateStatus.DRAFT, CandidateStatus.SCREENED},
    CandidateStatus.SHORTLISTED: frozenset(
        {
            CandidateStatus.PROTOCOL_READY,
            CandidateStatus.DEFERRED,
            *CLOSING_STATUSES,
        }
    ),
    CandidateStatus.DEFERRED: frozenset(
        {
            CandidateStatus.SCREENED,
            CandidateStatus.SHORTLISTED,
            CandidateStatus.PROTOCOL_READY,
            *CLOSING_STATUSES,
        }
    ),
    CandidateStatus.PROTOCOL_READY: frozenset({CandidateStatus.DEFERRED, *CLOSING_STATUSES}),
    CandidateStatus.DUPLICATE: frozenset(),
    CandidateStatus.ALREADY_ADDRESSED: frozenset(),
    CandidateStatus.INFEASIBLE: frozenset(),
    CandidateStatus.UNSUPPORTED: frozenset(),
}


class DispositionPlan(BaseModel):
    model_config = ConfigDict(frozen=True)

    candidate: Candidate
    transition: TransitionRecord
    routed_to: str


def plan_disposition(
    candidate: Candidate,
    decision: CandidateStatus,
    reason: str,
    comparison_ids: tuple[uuid.UUID, ...],
    actor: str,
) -> DispositionPlan:
    allowed = CANDIDATE_TRANSITIONS.get(candidate.status, frozenset())
    if decision not in allowed:
        raise InvalidStateTransition("candidate", candidate.status.value, decision.value)
    record = TransitionRecord(
        actor=actor,
        previous_revision=candidate.revision,
        new_revision=candidate.revision + 1,
        reason=reason,
        evidence_ids=comparison_ids,
    )
    updated = candidate.model_copy(
        update={
            "status": decision,
            "revision": record.new_revision,
            "updated_at": record.timestamp,
            "actor": actor,
            "abstain_reason": (
                reason if decision in CLOSING_STATUSES or decision is CandidateStatus.DEFERRED else None
            ),
        }
    )
    if decision in CLOSING_STATUSES:
        routed_to = "closed"
    elif decision is CandidateStatus.DEFERRED:
        routed_to = "triage"
    elif comparison_ids:
        routed_to = "replication"
    else:
        routed_to = "discovery_queue"
    return DispositionPlan(candidate=updated, transition=record, routed_to=routed_to)
