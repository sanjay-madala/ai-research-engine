"""Frozen domain contracts for SecondLook.

Owned by the orchestrator. Implementers must not edit this file; request
changes through a report. Every mutable record carries project_id, revision,
timestamps, actor and provenance (spec section 6.1).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def utc_now() -> datetime:
    return datetime.now(UTC)


class Mode(StrEnum):
    HISTORICAL_REPLAY = "historical_replay"
    LIVE_DISCOVERY = "live_discovery"
    PROSPECTIVE_EVALUATION = "prospective_evaluation"


class Role(StrEnum):
    RESEARCH_DIRECTOR = "research_director"
    CURATOR = "curator"
    SCIENTIST = "scientist"
    RESEARCH_ENGINEER = "research_engineer"
    INDEPENDENT_EVALUATOR = "independent_evaluator"
    OPERATOR = "operator"
    READER = "reader"


class DecisionCategory(StrEnum):
    PEER_REVIEWED_REJECTION = "peer_reviewed_rejection"
    DESK_REJECTION = "desk_rejection"
    WITHDRAWAL = "withdrawal"
    ACCEPTANCE = "acceptance"
    UNKNOWN = "unknown"


class DecisionLabelSource(StrEnum):
    DATASET_REPORTED = "dataset_reported"
    VENUE_VERIFIED = "venue_verified"


class RightsUse(StrEnum):
    METADATA_INDEXING = "metadata_indexing"
    LOCAL_STORAGE = "local_storage"
    MODEL_PROCESSING = "model_processing"
    EXTERNAL_MODEL_TRANSFER = "external_model_transfer"
    EXECUTION = "execution"
    EXCERPTING = "excerpting"
    REDISTRIBUTION = "redistribution"


class RightsDecision(StrEnum):
    ALLOWED = "allowed"
    DENIED = "denied"
    UNKNOWN = "unknown"


class SourceVersionState(StrEnum):
    REGISTERED = "registered"
    VERIFIED = "verified"
    PARSED = "parsed"
    INDEXED = "indexed"
    METADATA_ONLY = "metadata_only"
    INACCESSIBLE = "inaccessible"
    QUARANTINED = "quarantined"
    SUPERSEDED = "superseded"
    REMOVED = "removed"


class ObjectionState(StrEnum):
    EXTRACTED = "extracted"
    CHECKED = "checked"
    UNRESOLVED = "unresolved"
    ADJUDICATED = "adjudicated"
    PARTLY_ADDRESSED = "partly_addressed"
    ADDRESSED = "addressed"
    DISPUTED = "disputed"
    UNASSESSABLE = "unassessable"


class HypothesisState(StrEnum):
    DRAFT = "draft"
    SCREENED = "screened"
    SHORTLISTED = "shortlisted"
    PROTOCOL_READY = "protocol_ready"
    REGISTERED = "registered"
    DUPLICATE = "duplicate"
    ALREADY_ADDRESSED = "already_addressed"
    INFEASIBLE = "infeasible"
    UNSUPPORTED = "unsupported"
    DEFERRED = "deferred"


class RunState(StrEnum):
    REQUESTED = "requested"
    RESERVED = "reserved"
    QUEUED = "queued"
    RUNNING = "running"
    MEASURED = "measured"
    REVIEWED = "reviewed"
    CANCELLED = "cancelled"
    FAILED_INFRASTRUCTURE = "failed_infrastructure"
    FAILED_IMPLEMENTATION = "failed_implementation"
    INVALID_PROTOCOL = "invalid_protocol"
    CAPPED = "capped"


class FindingState(StrEnum):
    PROVISIONAL = "provisional"
    INDEPENDENTLY_CHECKED = "independently_checked"
    SIGNED = "signed"
    ARCHIVED = "archived"
    CONTRADICTED = "contradicted"
    INCONCLUSIVE = "inconclusive"
    REOPENED = "reopened"
    RETRACTED = "retracted"


class ObjectionCode(StrEnum):
    BASE = "BASE"
    ABL = "ABL"
    STAT = "STAT"
    SCALE = "SCALE"
    GEN = "GEN"
    THEORY = "THEORY"
    COST = "COST"
    NOV = "NOV"
    COMM = "COMM"
    DATA = "DATA"
    INTEGRITY = "INTEGRITY"
    OTHER = "OTHER"


class ClaimType(StrEnum):
    OBSERVATION = "observation"
    CONJECTURE = "conjecture"
    MATHEMATICAL_STATEMENT = "mathematical_statement"
    ASSUMPTION = "assumption"
    PROPOSED_METHOD = "proposed_method"


class VersionClaimStatus(StrEnum):
    RETAINED = "retained"
    NARROWED = "narrowed"
    EXTENDED = "extended"
    CORRECTED = "corrected"
    CONTRADICTED = "contradicted"
    ABSENT = "absent"
    UNCERTAIN = "uncertain"


class RelationPredicate(StrEnum):
    PROPOSES = "PROPOSES"
    DEPENDS_ON = "DEPENDS_ON"
    CHALLENGES = "CHALLENGES"
    ANSWERS = "ANSWERS"
    ADDRESSES = "ADDRESSES"
    ENABLES = "ENABLES"
    CONTRADICTS = "CONTRADICTS"
    REPLICATES = "REPLICATES"
    DERIVED_FROM = "DERIVED_FROM"
    SUPERSEDES = "SUPERSEDES"
    CITES = "CITES"


class RelationStatus(StrEnum):
    PROPOSED = "proposed"
    VERIFIED = "verified"
    DISPUTED = "disputed"
    REJECTED = "rejected"


class CandidateStatus(StrEnum):
    DRAFT = "draft"
    SCREENED = "screened"
    SHORTLISTED = "shortlisted"
    DUPLICATE = "duplicate"
    ALREADY_ADDRESSED = "already_addressed"
    INFEASIBLE = "infeasible"
    UNSUPPORTED = "unsupported"
    DEFERRED = "deferred"
    PROTOCOL_READY = "protocol_ready"


class ProtocolStatus(StrEnum):
    DRAFT = "draft"
    REGISTERED = "registered"
    SUPERSEDED = "superseded"


class EvidenceLevel(StrEnum):
    E0 = "E0"
    E1 = "E1"
    E2 = "E2"
    E3 = "E3"
    E4 = "E4"


class Verdict(StrEnum):
    USEFUL_BENEFIT = "useful_benefit"
    RULED_OUT = "ruled_out"
    HARM = "harm"
    INCONCLUSIVE = "inconclusive"
    NO_VERDICT = "no_verdict"


class Arm(StrEnum):
    A = "A"
    B = "B"
    C = "C"
    D = "D"
    E = "E"


class StrategyName(StrEnum):
    CHANGED_FEASIBILITY = "changed_feasibility"
    COMPLEMENTARY_WEAKNESSES = "complementary_weaknesses"
    DOMAIN_TRANSFER = "domain_transfer"
    SCALE_DEPENDENCE = "scale_dependence"
    THEORETICAL_BRIDGE = "theoretical_bridge"
    UNEXPECTED_NEGATIVE_RESULT = "unexpected_negative_result"
    DISAGREEMENT_ACROSS_STUDIES = "disagreement_across_studies"


class Factor(StrEnum):
    IMPORTANCE = "importance"
    EVIDENCE_QUALITY = "evidence_quality"
    ENABLING_CHANGE = "enabling_change"
    DISTINCT_CONTRIBUTION = "distinct_contribution"
    DISCRIMINATING_POWER = "discriminating_power"
    FEASIBILITY = "feasibility"
    REPRODUCIBILITY = "reproducibility"


class ScoreBand(StrEnum):
    PANEL_REVIEW = "panel_review"
    MORE_EVIDENCE = "more_evidence"
    ARCHIVE = "archive"


class Provenance(BaseModel):
    model_config = ConfigDict(frozen=True)

    source: str
    source_version: str | None = None
    retrieved_at: datetime | None = None
    extractor: str | None = None
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class MutableRecord(BaseModel):
    """Envelope shared by every mutable record (spec section 6.1)."""

    model_config = ConfigDict(frozen=True)

    id: uuid.UUID = Field(default_factory=uuid.uuid4)
    project_id: uuid.UUID
    revision: int = Field(default=1, ge=1)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    actor: str = Field(min_length=1)
    provenance: Provenance

    @field_validator("created_at", "updated_at")
    @classmethod
    def _require_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("timestamps must be timezone-aware UTC")
        return value.astimezone(UTC)


class Work(MutableRecord):
    canonical_id: str = Field(min_length=1)
    aliases: tuple[str, ...] = ()
    topic: str | None = None
    public_attribution: str | None = None
    family_id: uuid.UUID | None = None
    merge_status: Literal["single", "merged", "split"] = "single"


class Version(MutableRecord):
    work_id: uuid.UUID
    source: str
    external_id: str
    source_revision: str
    public_time: datetime | None = None
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    rights_id: uuid.UUID | None = None
    superseded_version_id: uuid.UUID | None = None
    state: SourceVersionState = SourceVersionState.REGISTERED


class Submission(MutableRecord):
    version_id: uuid.UUID
    venue: str
    year: int
    forum: str | None = None
    original_decision: str
    normalized_decision: DecisionCategory
    label_source: DecisionLabelSource
    decision_note: str | None = None
    decision_available: bool = False


class EvidenceSpan(MutableRecord):
    version_id: uuid.UUID
    locator: str = Field(min_length=1)
    artifact_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    page: int | None = Field(default=None, ge=1)
    start_offset: int | None = Field(default=None, ge=0)
    end_offset: int | None = Field(default=None, ge=0)
    text_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    extractor: str
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class Claim(MutableRecord):
    version_id: uuid.UUID
    claim_type: ClaimType
    text: str = Field(min_length=1)
    population: str | None = None
    intervention: str | None = None
    comparator: str | None = None
    outcome: str | None = None
    conditions: str | None = None
    uncertainty: str | None = None
    evidence_ids: tuple[uuid.UUID, ...] = ()


class Mechanism(MutableRecord):
    name: str
    operation: str
    inputs: tuple[str, ...] = ()
    outputs: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    resource_requirements: tuple[str, ...] = ()
    failure_modes: tuple[str, ...] = ()
    units: str | None = None


class Criticism(MutableRecord):
    source_note: str
    speaker_type: Literal["reviewer", "meta_review", "decision", "author", "curator", "engine"]
    claim_ids: tuple[uuid.UUID, ...]
    taxonomy: tuple[ObjectionCode, ...]
    severity: int = Field(ge=0, le=4)
    agreement: int = Field(ge=0, le=4)
    confidence: int = Field(ge=0, le=4)
    response_ids: tuple[uuid.UUID, ...] = ()
    current_status: ObjectionState = ObjectionState.EXTRACTED
    evidence_ids: tuple[uuid.UUID, ...] = ()


class Relation(MutableRecord):
    subject_id: uuid.UUID
    predicate: RelationPredicate
    object_id: uuid.UUID
    scope: str | None = None
    supporting_span_ids: tuple[uuid.UUID, ...] = ()
    opposing_span_ids: tuple[uuid.UUID, ...] = ()
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    verifier: str | None = None
    status: RelationStatus = RelationStatus.PROPOSED


class Snapshot(MutableRecord):
    mode: Mode
    permitted_record_ids: tuple[uuid.UUID, ...]
    record_hashes: dict[str, str]
    cutoff: datetime | None
    policy_version: str
    index_version: str
    manifest_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    sealed_at: datetime | None = None


class Candidate(MutableRecord):
    snapshot_id: uuid.UUID
    strategy: StrategyName
    source_claim_ids: tuple[uuid.UUID, ...]
    objection_ids: tuple[uuid.UUID, ...]
    proposed_change: str
    counterargument: str
    prediction: str
    failure_condition: str
    primary_metric: str
    nearest_work_ids: tuple[uuid.UUID, ...] = ()
    score_factors: dict[Factor, int | None] = Field(default_factory=dict)
    score: float | None = None
    band: ScoreBand | None = None
    abstain_reason: str | None = None
    confidence_low: float | None = None
    confidence_high: float | None = None
    status: CandidateStatus = CandidateStatus.DRAFT


class VersionDifference(BaseModel):
    """Claim-level difference between two versions of a work (spec section 6.2)."""

    model_config = ConfigDict(frozen=True)

    version_id: uuid.UUID
    status: VersionClaimStatus
    summary: str = Field(min_length=1)


class SearchLog(MutableRecord):
    query: str
    source: str
    filters: dict[str, str] = Field(default_factory=dict)
    searched_at: datetime
    ranked_hits: tuple[str, ...] = ()
    inspected_items: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()
    reviewer: str | None = None


class Protocol(MutableRecord):
    hypothesis: str
    protocol_version: int = Field(ge=1)
    primary_endpoint: str
    controls: tuple[str, ...]
    split_digest: str
    seeds: tuple[int, ...]
    analysis_plan: str
    cost_cap_usd: float = Field(ge=0)
    approval_digest: str | None = None
    status: ProtocolStatus = ProtocolStatus.DRAFT


class Run(MutableRecord):
    protocol_id: uuid.UUID
    implementation_digest: str
    environment: dict[str, str]
    input_hashes: tuple[str, ...]
    hardware: str
    seed: int
    status: RunState = RunState.REQUESTED
    resource_use: dict[str, float] = Field(default_factory=dict)
    outputs: dict[str, str] = Field(default_factory=dict)


class Finding(MutableRecord):
    run_ids: tuple[uuid.UUID, ...]
    effect: float | None
    interval: tuple[float, float] | None
    exclusions: tuple[str, ...] = ()
    competing_explanations: tuple[str, ...] = ()
    independence_level: EvidenceLevel
    verdict: Verdict
    signatory_ids: tuple[str, ...] = ()
    state: FindingState = FindingState.PROVISIONAL


class LedgerEntry(MutableRecord):
    reservation_id: uuid.UUID
    currency: str
    resource: str
    quantity: float
    rate_version: str
    actual_cost: float | None = None
    event_key: str


class AuditEvent(MutableRecord):
    entity_type: str
    entity_id: uuid.UUID
    prior_revision: int
    operation: str
    reason: str
    correlation_id: uuid.UUID


class TransitionRecord(BaseModel):
    """Payload required by every state transition (spec section 3.1)."""

    model_config = ConfigDict(frozen=True)

    actor: str = Field(min_length=1)
    timestamp: datetime = Field(default_factory=utc_now)
    previous_revision: int = Field(ge=1)
    new_revision: int = Field(ge=2)
    reason: str = Field(min_length=1)
    evidence_ids: tuple[uuid.UUID, ...] = ()

    @field_validator("timestamp")
    @classmethod
    def _require_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None:
            raise ValueError("timestamps must be timezone-aware UTC")
        return value.astimezone(UTC)


class ErrorEnvelope(BaseModel):
    """Machine-readable API error (spec section 15)."""

    code: str
    message: str
    field: str | None = None
    retryable: bool = False
    trace_id: str | None = None


JsonDict = dict[str, Any]
