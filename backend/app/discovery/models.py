"""Discovery contracts: strategy signals, hits, retrieval, generation, review.

These models are internal to the discovery slice. They compose the frozen
domain types (``app.domain.types``) rather than extending them.
"""

from __future__ import annotations

import uuid
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from app.domain.types import ObjectionCode, StrategyName


class CheckStatus(StrEnum):
    PASS = "pass"
    FAIL = "fail"
    UNKNOWN = "unknown"


class PreShortlistCheck(BaseModel):
    """One required check a strategy must run before a hit may be shortlisted."""

    model_config = ConfigDict(frozen=True)

    code: str = Field(min_length=1)
    requirement: str = Field(min_length=1)
    status: CheckStatus
    detail: str = ""


class StrategyHit(BaseModel):
    """Structured output of a strategy evaluation (spec section 7.1)."""

    model_config = ConfigDict(frozen=True)

    strategy: StrategyName
    claim_ids: tuple[uuid.UUID, ...]
    objection_codes: tuple[ObjectionCode, ...] = ()
    rationale: str = Field(min_length=1)
    checks: tuple[PreShortlistCheck, ...]

    def shortlistable(self) -> bool:
        return bool(self.checks) and all(c.status is CheckStatus.PASS for c in self.checks)


class ResourceRepricing(BaseModel):
    """Changed feasibility: a binding constraint against a later development."""

    model_config = ConfigDict(frozen=True)

    resource: str = Field(min_length=1)
    original_amount: float = Field(gt=0)
    current_amount: float = Field(ge=0)
    quality_equivalent: bool | None = None
    remaining_bottleneck: str | None = None


class CapabilityPairing(BaseModel):
    """Complementary weaknesses: A's missing capability meets B's output."""

    model_config = ConfigDict(frozen=True)

    missing_capability: str = Field(min_length=1)
    measured_output: str = Field(min_length=1)
    interfaces_verified: bool | None = None
    assumptions_verified: bool | None = None
    overhead_measured: bool | None = None
    controls: tuple[str, ...] = ()


class TransferMapping(BaseModel):
    """Domain transfer: same operation and constraints in another field."""

    model_config = ConfigDict(frozen=True)

    operation: str = Field(min_length=1)
    constraints: tuple[str, ...] = ()
    constraint_mapping: dict[str, str] = Field(default_factory=dict)
    field_specific_terms: tuple[str, ...] = ()
    mapped_components: tuple[str, ...] = ()
    breaking_components: tuple[str, ...] = ()
    target_domain_baseline: str | None = None


class ScaleEvidence(BaseModel):
    """Scale dependence: an effect supported at a narrow scale only."""

    model_config = ConfigDict(frozen=True)

    effect: str = Field(min_length=1)
    scales_supported: tuple[str, ...] = ()
    planned_sweep_points: int = Field(default=0, ge=0)
    cheaper_falsification: str | None = None


class ProofGapBridge(BaseModel):
    """Theoretical bridge: a proof gap matched to a compatible theorem."""

    model_config = ConfigDict(frozen=True)

    proof_gap: str = Field(min_length=1)
    theorem_assumptions: tuple[str, ...] = ()
    mapped_assumptions: dict[str, str] = Field(default_factory=dict)
    counterexample_searched: bool = False
    counterexample: str | None = None
    expert_proof_review: bool | None = None


class NegativeResultSignal(BaseModel):
    """Unexpected negative result: reversal or anomalous ablation."""

    model_config = ConfigDict(frozen=True)

    consistent_reversal: bool = False
    anomalous_ablation: bool = False
    variance_checked: bool | None = None
    selection_checked: bool | None = None
    reporting_artefact_checked: bool | None = None


class DisagreementSignal(BaseModel):
    """Disagreement across studies: compatible endpoints, opposing effects."""

    model_config = ConfigDict(frozen=True)

    claim_a_endpoint: str = Field(min_length=1)
    claim_b_endpoint: str = Field(min_length=1)
    effect_a: float
    effect_b: float
    units_normalized: bool | None = None
    moderator: str | None = None
    tasks_compatible: bool | None = None


class DiscoverySignals(BaseModel):
    """All structured inputs a strategy may match against."""

    model_config = ConfigDict(frozen=True)

    claim_ids: tuple[uuid.UUID, ...] = Field(min_length=1)
    objection_codes: tuple[ObjectionCode, ...] = ()
    mechanism_family: str | None = None
    repricing: ResourceRepricing | None = None
    capability_pairing: CapabilityPairing | None = None
    transfer: TransferMapping | None = None
    scale: ScaleEvidence | None = None
    proof_bridge: ProofGapBridge | None = None
    negative_result: NegativeResultSignal | None = None
    disagreement: DisagreementSignal | None = None
