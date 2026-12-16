"""Candidate disposition transitions (spec section 3.1).

The candidate machine is owned by ``app.domain.states`` (R14); this module only
plans a move: it builds the domain ``TransitionRecord``, asks the shared
``check_transition`` to validate it, and annotates the candidate for the
discovery list (abstention reason included).
"""

from __future__ import annotations

import uuid

from pydantic import BaseModel, ConfigDict

from app.domain.states import MACHINES, check_transition
from app.domain.types import Candidate, CandidateStatus, TransitionRecord

CANDIDATE_MACHINE = MACHINES["candidate"]
CLOSING_STATUSES = frozenset(
    status for status, next_states in CANDIDATE_MACHINE.items() if not next_states
)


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
    record = TransitionRecord(
        actor=actor,
        previous_revision=candidate.revision,
        new_revision=candidate.revision + 1,
        reason=reason,
        evidence_ids=comparison_ids,
    )
    check_transition("candidate", candidate.status, decision, record)
    updated = candidate.model_copy(
        update={
            "status": decision,
            "revision": record.new_revision,
            "updated_at": record.timestamp,
            "actor": actor,
            "abstain_reason": (
                reason
                if decision in CLOSING_STATUSES or decision is CandidateStatus.DEFERRED
                else None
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
