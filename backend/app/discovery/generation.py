"""Candidate generation and the separate skeptic pass (spec section 7.2).

A complete proposal carries one intervention, a plausible alternative
explanation, a measurable prediction, a failure condition and a minimal
experiment. Proposals are deduplicated by (claim, intervention, regime,
endpoint); evidence from equivalent proposals is retained. The skeptic pass
runs separately and returns the strongest reason to reject.
"""

from __future__ import annotations

import re
import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.discovery.screening import MethodProfile, RejectionLog, TaskProfile, screen
from app.domain.types import StrategyName

REQUIRED_FIELDS = (
    "intervention",
    "alternative_explanation",
    "prediction",
    "failure_condition",
    "minimal_experiment",
    "regime",
    "endpoint",
    "mechanism_family",
)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


class ProposalDraft(BaseModel):
    model_config = ConfigDict(frozen=True)

    draft_id: str = Field(min_length=1)
    claim_ids: tuple[uuid.UUID, ...] = Field(min_length=1)
    objection_ids: tuple[uuid.UUID, ...] = ()
    strategy: StrategyName
    mechanism_family: str = ""
    regime: str = ""
    endpoint: str = ""
    intervention: str = ""
    alternative_explanation: str = ""
    prediction: str = ""
    failure_condition: str = ""
    minimal_experiment: str = ""
    evidence_ids: tuple[uuid.UUID, ...] = ()
    method: MethodProfile | None = None
    task: TaskProfile | None = None


class GenerationIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    field: str
    message: str


class GeneratedCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    draft: ProposalDraft
    equivalent_draft_ids: tuple[str, ...] = ()
    evidence_ids: tuple[uuid.UUID, ...] = ()


class DedupRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    kept_draft_id: str
    dropped_draft_ids: tuple[str, ...]
    retained_evidence_ids: tuple[uuid.UUID, ...]


class GenerationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    candidates: tuple[GeneratedCandidate, ...] = ()
    issues: tuple[GenerationIssue, ...] = ()
    dedup: tuple[DedupRecord, ...] = ()


def _dedup_key(draft: ProposalDraft) -> tuple[str, ...]:
    return (
        ",".join(sorted(str(c) for c in draft.claim_ids)),
        _normalize(draft.intervention),
        _normalize(draft.regime),
        _normalize(draft.endpoint),
    )


def generate_candidates(
    drafts: tuple[ProposalDraft, ...], rejection_log: RejectionLog | None = None
) -> GenerationResult:
    issues: list[GenerationIssue] = []
    kept: dict[tuple[str, ...], GeneratedCandidate] = {}
    order: list[tuple[str, ...]] = []
    merged: dict[tuple[str, ...], list[str]] = {}
    evidence: dict[tuple[str, ...], list[uuid.UUID]] = {}
    for draft in drafts:
        if draft.method is not None and draft.task is not None:
            screening = screen(draft.method, draft.task)
            if not screening.compatible:
                for rejection in screening.rejections:
                    recorded = (
                        rejection_log.record(rejection) if rejection_log is not None else True
                    )
                    note = "" if recorded else " (previously rejected)"
                    issues.append(
                        GenerationIssue(
                            field="incompatibility",
                            message=f"{rejection.code}{note}: {rejection.detail}",
                        )
                    )
                continue
        missing = [f for f in REQUIRED_FIELDS if not getattr(draft, f).strip()]
        if missing:
            issues.extend(
                GenerationIssue(field=f, message=f"{f} is required for a candidate")
                for f in missing
            )
            continue
        key = _dedup_key(draft)
        if key not in kept:
            kept[key] = GeneratedCandidate(draft=draft, evidence_ids=draft.evidence_ids)
            order.append(key)
            merged[key] = []
            evidence[key] = list(draft.evidence_ids)
            continue
        merged[key].append(draft.draft_id)
        for item in draft.evidence_ids:
            if item not in evidence[key]:
                evidence[key].append(item)
    candidates: list[GeneratedCandidate] = []
    dedup: list[DedupRecord] = []
    for key in order:
        candidate = kept[key]
        retained = tuple(evidence[key])
        candidates.append(
            candidate.model_copy(
                update={
                    "equivalent_draft_ids": tuple(merged[key]),
                    "evidence_ids": retained,
                }
            )
        )
        if merged[key]:
            dedup.append(
                DedupRecord(
                    kept_draft_id=candidate.draft.draft_id,
                    dropped_draft_ids=tuple(merged[key]),
                    retained_evidence_ids=retained,
                )
            )
    return GenerationResult(candidates=tuple(candidates), issues=tuple(issues), dedup=tuple(dedup))


class PriorWorkRef(BaseModel):
    model_config = ConfigDict(frozen=True)

    work_id: str
    title: str
    task: str | None = None
    direction: int = 0
    equivalent: bool = False


class SkepticReview(BaseModel):
    model_config = ConfigDict(frozen=True)

    strongest_objection: str = Field(min_length=1)
    evidence_needed: str = Field(min_length=1)
    recommendation: Literal["proceed", "revise", "reject"]
    prior_work_ids: tuple[str, ...] = ()


def skeptic_pass(
    candidate: GeneratedCandidate, prior_work: tuple[PriorWorkRef, ...] = ()
) -> SkepticReview:
    """A separate criticism pass: the strongest reason to reject, not praise."""
    equivalent = [p for p in prior_work if p.equivalent]
    if equivalent:
        prior = equivalent[0]
        return SkepticReview(
            strongest_objection=(
                f"Equivalent prior experiment '{prior.title}' already tests this; the proposal "
                "adds no new discriminating evidence."
            ),
            evidence_needed="a prior-work comparison showing a remaining difference",
            recommendation="reject",
            prior_work_ids=tuple(p.work_id for p in equivalent),
        )
    conflicting = [p for p in prior_work if p.direction < 0]
    if conflicting:
        prior = conflicting[0]
        scope = f" under {prior.task}" if prior.task else ""
        return SkepticReview(
            strongest_objection=(
                f"Prior work '{prior.title}' reports the opposite effect{scope}; the regime "
                "transfer is unproven."
            ),
            evidence_needed="a regime-specific reason the effect should reverse",
            recommendation="revise",
            prior_work_ids=(prior.work_id,),
        )
    has_control = "control" in candidate.draft.minimal_experiment.lower()
    return SkepticReview(
        strongest_objection=(
            "The predicted gain could be produced by "
            f"'{candidate.draft.alternative_explanation}'; the experiment must separate it "
            "from the intervention."
        ),
        evidence_needed="a control matched on the alternative explanation",
        recommendation="proceed" if has_control else "revise",
    )
