"""Priority pipeline (spec section 7.4).

Eligibility gates run first, then novelty suppression, scoring with bands and
an uncertainty range for disputed factors, and a family quota over the first
ten. The unconstrained ranking is logged separately. A score can never
approve spending.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.domain.types import Factor, ScoreBand
from app.shared.scoring import (
    Eligibility,
    FamilyQuota,
    ScoreResult,
    compute_score,
    eligible,
    enforce_family_quota,
    rank_key,
)

Outcome = Literal["ranked", "triage", "suppressed", "replication"]


class PriorityInput(BaseModel):
    model_config = ConfigDict(frozen=True)

    candidate_id: str = Field(min_length=1)
    mechanism_family: str = Field(min_length=1)
    eligibility: Eligibility
    ratings: dict[Factor, int | None]
    disputed: frozenset[Factor] = frozenset()
    cost_usd: float = Field(default=0.0, ge=0)


class RankedCandidate(BaseModel):
    model_config = ConfigDict(frozen=True)

    candidate_id: str
    mechanism_family: str
    score: ScoreResult
    band: ScoreBand | None
    rank: int


class PriorityDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    candidate_id: str
    outcome: Outcome
    reason: str = ""


class PriorityResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    ranked: tuple[RankedCandidate, ...]
    unconstrained: tuple[RankedCandidate, ...]
    suppressed: tuple[PriorityDecision, ...] = ()
    replication: tuple[PriorityDecision, ...] = ()
    triage: tuple[PriorityDecision, ...] = ()
    approves_spending: bool = False
    spending_requires: str = "research_director"


def _failed_gates(gate: Eligibility) -> tuple[str, ...]:
    names = (
        "traceable_claims",
        "remaining_objection",
        "feasible_measurement",
        "applicable_permissions",
        "allowed_scope",
        "cost_estimate",
    )
    return tuple(name for name in names if not getattr(gate, name))


def prioritize(
    items: tuple[PriorityInput, ...],
    quota: FamilyQuota | None = None,
    limit: int = 10,
) -> PriorityResult:
    suppressed: list[PriorityDecision] = []
    replication: list[PriorityDecision] = []
    triage: list[PriorityDecision] = []
    scored: list[tuple[PriorityInput, ScoreResult]] = []
    for item in items:
        gate = item.eligibility
        if gate.deliberate_replication:
            replication.append(
                PriorityDecision(
                    candidate_id=item.candidate_id,
                    outcome="replication",
                    reason="deliberate replication routes to the separate replication list",
                )
            )
            continue
        if gate.equivalent_prior_work:
            suppressed.append(
                PriorityDecision(
                    candidate_id=item.candidate_id,
                    outcome="suppressed",
                    reason="equivalent prior work suppresses the discovery candidate",
                )
            )
            continue
        failed = _failed_gates(gate)
        if failed or not eligible(gate):
            triage.append(
                PriorityDecision(
                    candidate_id=item.candidate_id,
                    outcome="triage",
                    reason="missing evidence: " + ", ".join(failed),
                )
            )
            continue
        score = compute_score(item.ratings, disputed=item.disputed)
        if score.total is None:
            triage.append(
                PriorityDecision(
                    candidate_id=item.candidate_id,
                    outcome="triage",
                    reason=f"pending adjudication: {score.display}",
                )
            )
            continue
        scored.append((item, score))
    costs = {item.candidate_id: item.cost_usd for item, _ in scored}
    scored.sort(key=lambda pair: rank_key(pair[1].total or 0.0, costs[pair[0].candidate_id], pair[0].candidate_id))
    unconstrained = tuple(
        RankedCandidate(
            candidate_id=item.candidate_id,
            mechanism_family=item.mechanism_family,
            score=score,
            band=score.band,
            rank=index,
        )
        for index, (item, score) in enumerate(scored, start=1)
    )
    ordered_ids = [(r.candidate_id, r.mechanism_family) for r in unconstrained]
    kept = set(enforce_family_quota(ordered_ids, quota or FamilyQuota(), limit=limit))
    ranked = tuple(r for r in unconstrained if r.candidate_id in kept)
    return PriorityResult(
        ranked=ranked,
        unconstrained=unconstrained,
        suppressed=tuple(suppressed),
        replication=tuple(replication),
        triage=tuple(triage),
    )
