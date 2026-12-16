"""State machines from spec section 3.1.

Owned by the orchestrator. Transitions require a TransitionRecord carrying
actor, timestamp, previous and new revision, reason and related evidence IDs.
"""

from __future__ import annotations

from collections.abc import Mapping

from app.domain.errors import InvalidStateTransition
from app.domain.types import (
    CandidateStatus,
    FindingState,
    HypothesisState,
    ObjectionState,
    RunState,
    SourceVersionState,
    TransitionRecord,
)

Machine = Mapping[str, frozenset[str]]

SOURCE_VERSION: Machine = {
    SourceVersionState.REGISTERED: frozenset({SourceVersionState.VERIFIED, SourceVersionState.INACCESSIBLE, SourceVersionState.QUARANTINED}),
    SourceVersionState.VERIFIED: frozenset({SourceVersionState.PARSED, SourceVersionState.METADATA_ONLY, SourceVersionState.QUARANTINED}),
    SourceVersionState.PARSED: frozenset({SourceVersionState.INDEXED, SourceVersionState.QUARANTINED}),
    SourceVersionState.INDEXED: frozenset({SourceVersionState.SUPERSEDED, SourceVersionState.REMOVED}),
    SourceVersionState.METADATA_ONLY: frozenset({SourceVersionState.REMOVED}),
    SourceVersionState.INACCESSIBLE: frozenset({SourceVersionState.VERIFIED, SourceVersionState.REMOVED}),
    SourceVersionState.QUARANTINED: frozenset({SourceVersionState.VERIFIED, SourceVersionState.REMOVED}),
    SourceVersionState.SUPERSEDED: frozenset({SourceVersionState.REMOVED}),
    SourceVersionState.REMOVED: frozenset(),
}

OBJECTION: Machine = {
    ObjectionState.EXTRACTED: frozenset({ObjectionState.CHECKED, ObjectionState.UNASSESSABLE}),
    ObjectionState.CHECKED: frozenset({ObjectionState.UNRESOLVED, ObjectionState.ADJUDICATED, ObjectionState.DISPUTED}),
    ObjectionState.UNRESOLVED: frozenset({ObjectionState.ADJUDICATED, ObjectionState.PARTLY_ADDRESSED, ObjectionState.ADDRESSED, ObjectionState.DISPUTED, ObjectionState.UNASSESSABLE}),
    ObjectionState.ADJUDICATED: frozenset({ObjectionState.ADDRESSED, ObjectionState.PARTLY_ADDRESSED, ObjectionState.UNRESOLVED, ObjectionState.DISPUTED}),
    ObjectionState.PARTLY_ADDRESSED: frozenset({ObjectionState.ADDRESSED, ObjectionState.UNRESOLVED, ObjectionState.DISPUTED}),
    ObjectionState.ADDRESSED: frozenset({ObjectionState.UNRESOLVED, ObjectionState.DISPUTED}),
    ObjectionState.DISPUTED: frozenset({ObjectionState.ADJUDICATED}),
    ObjectionState.UNASSESSABLE: frozenset(),
}

HYPOTHESIS: Machine = {
    HypothesisState.DRAFT: frozenset({HypothesisState.SCREENED, HypothesisState.DUPLICATE, HypothesisState.UNSUPPORTED}),
    HypothesisState.SCREENED: frozenset({HypothesisState.SHORTLISTED, HypothesisState.ALREADY_ADDRESSED, HypothesisState.INFEASIBLE, HypothesisState.DEFERRED, HypothesisState.DUPLICATE}),
    HypothesisState.SHORTLISTED: frozenset({HypothesisState.PROTOCOL_READY, HypothesisState.DEFERRED, HypothesisState.INFEASIBLE}),
    HypothesisState.PROTOCOL_READY: frozenset({HypothesisState.REGISTERED, HypothesisState.DEFERRED}),
    HypothesisState.REGISTERED: frozenset(),
    HypothesisState.DUPLICATE: frozenset(),
    HypothesisState.ALREADY_ADDRESSED: frozenset(),
    HypothesisState.INFEASIBLE: frozenset({HypothesisState.SCREENED}),
    HypothesisState.UNSUPPORTED: frozenset(),
    HypothesisState.DEFERRED: frozenset({HypothesisState.SCREENED}),
}

RUN: Machine = {
    RunState.REQUESTED: frozenset({RunState.RESERVED, RunState.CANCELLED, RunState.CAPPED}),
    RunState.RESERVED: frozenset({RunState.QUEUED, RunState.CANCELLED, RunState.CAPPED}),
    RunState.QUEUED: frozenset({RunState.RUNNING, RunState.CANCELLED}),
    RunState.RUNNING: frozenset({RunState.MEASURED, RunState.CANCELLED, RunState.FAILED_INFRASTRUCTURE, RunState.FAILED_IMPLEMENTATION, RunState.INVALID_PROTOCOL}),
    RunState.MEASURED: frozenset({RunState.REVIEWED}),
    RunState.REVIEWED: frozenset(),
    RunState.CANCELLED: frozenset(),
    RunState.FAILED_INFRASTRUCTURE: frozenset({RunState.QUEUED}),
    RunState.FAILED_IMPLEMENTATION: frozenset(),
    RunState.INVALID_PROTOCOL: frozenset(),
    RunState.CAPPED: frozenset(),
}

FINDING: Machine = {
    FindingState.PROVISIONAL: frozenset({FindingState.INDEPENDENTLY_CHECKED, FindingState.INCONCLUSIVE, FindingState.CONTRADICTED, FindingState.REOPENED}),
    FindingState.INDEPENDENTLY_CHECKED: frozenset({FindingState.SIGNED, FindingState.CONTRADICTED, FindingState.REOPENED}),
    FindingState.SIGNED: frozenset({FindingState.ARCHIVED, FindingState.REOPENED, FindingState.RETRACTED}),
    FindingState.ARCHIVED: frozenset({FindingState.REOPENED}),
    FindingState.CONTRADICTED: frozenset({FindingState.REOPENED}),
    FindingState.INCONCLUSIVE: frozenset({FindingState.REOPENED}),
    FindingState.REOPENED: frozenset({FindingState.PROVISIONAL}),
    FindingState.RETRACTED: frozenset(),
}

CANDIDATE: Machine = {
    CandidateStatus.DRAFT: frozenset({CandidateStatus.SCREENED}),
    CandidateStatus.SCREENED: frozenset({CandidateStatus.SHORTLISTED, CandidateStatus.DUPLICATE, CandidateStatus.ALREADY_ADDRESSED, CandidateStatus.INFEASIBLE, CandidateStatus.UNSUPPORTED, CandidateStatus.DEFERRED}),
    CandidateStatus.SHORTLISTED: frozenset({CandidateStatus.PROTOCOL_READY, CandidateStatus.DEFERRED, CandidateStatus.INFEASIBLE}),
    CandidateStatus.PROTOCOL_READY: frozenset({CandidateStatus.DEFERRED}),
    CandidateStatus.DUPLICATE: frozenset(),
    CandidateStatus.ALREADY_ADDRESSED: frozenset(),
    CandidateStatus.INFEASIBLE: frozenset(),
    CandidateStatus.UNSUPPORTED: frozenset(),
    CandidateStatus.DEFERRED: frozenset({CandidateStatus.SCREENED}),
}

MACHINES: Mapping[str, Machine] = {
    "source_version": SOURCE_VERSION,
    "objection": OBJECTION,
    "hypothesis": HYPOTHESIS,
    "run": RUN,
    "finding": FINDING,
    "candidate": CANDIDATE,
}


def check_transition(machine_name: str, old: str, new: str, record: TransitionRecord) -> None:
    machine = MACHINES[machine_name]
    if old not in machine:
        raise InvalidStateTransition(machine_name, old, new)
    if new not in machine[old]:
        raise InvalidStateTransition(machine_name, old, new)
    if record.new_revision != record.previous_revision + 1:
        raise InvalidStateTransition(
            machine_name, f"rev {record.previous_revision}", f"rev {record.new_revision}"
        )
