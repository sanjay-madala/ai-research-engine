"""Priority score (spec section 7.4).

Rate each factor 0-4 with a written reason. Unknown stays null and requires
adjudication. score = sum(weight * rating / 4). Round only for display.
"""

from __future__ import annotations

from collections.abc import Mapping

from pydantic import BaseModel, ConfigDict, Field

from app.domain.types import Factor, ScoreBand

WEIGHTS: Mapping[Factor, int] = {
    Factor.IMPORTANCE: 20,
    Factor.EVIDENCE_QUALITY: 15,
    Factor.ENABLING_CHANGE: 15,
    Factor.DISTINCT_CONTRIBUTION: 15,
    Factor.DISCRIMINATING_POWER: 15,
    Factor.FEASIBILITY: 10,
    Factor.REPRODUCIBILITY: 10,
}

PANEL_REVIEW_MIN = 75.0
MORE_EVIDENCE_MIN = 55.0


class ScoreResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    total: float | None
    band: ScoreBand | None
    display: str
    range_low: float | None = None
    range_high: float | None = None


def _band(total: float) -> ScoreBand:
    if total >= PANEL_REVIEW_MIN:
        return ScoreBand.PANEL_REVIEW
    if total >= MORE_EVIDENCE_MIN:
        return ScoreBand.MORE_EVIDENCE
    return ScoreBand.ARCHIVE


def compute_score(
    ratings: Mapping[Factor, int | None],
    disputed: frozenset[Factor] = frozenset(),
) -> ScoreResult:
    confirmed = {f: v for f, v in ratings.items() if v is not None}
    missing = [f.value for f in WEIGHTS if f not in confirmed]
    if missing:
        return ScoreResult(total=None, band=None, display=f"pending adjudication: {', '.join(missing)}")
    total = sum(WEIGHTS[f] * confirmed[f] / 4 for f in WEIGHTS)
    low = sum(
        WEIGHTS[f] * (max(0, confirmed[f] - 1) if f in disputed else confirmed[f]) / 4
        for f in WEIGHTS
    )
    high = sum(
        WEIGHTS[f] * (min(4, confirmed[f] + 1) if f in disputed else confirmed[f]) / 4
        for f in WEIGHTS
    )
    return ScoreResult(
        total=total,
        band=_band(total),
        display=f"{total:.1f}",
        range_low=low,
        range_high=high,
    )


class Eligibility(BaseModel):
    model_config = ConfigDict(frozen=True)

    traceable_claims: bool
    remaining_objection: bool
    feasible_measurement: bool
    applicable_permissions: bool
    allowed_scope: bool
    cost_estimate: bool
    equivalent_prior_work: bool
    deliberate_replication: bool = False


def eligible(gate: Eligibility) -> bool:
    basic = all(
        [
            gate.traceable_claims,
            gate.remaining_objection,
            gate.feasible_measurement,
            gate.applicable_permissions,
            gate.allowed_scope,
            gate.cost_estimate,
        ]
    )
    return basic and not gate.equivalent_prior_work and not gate.deliberate_replication


def rank_key(score: float, cost_usd: float, candidate_id: str) -> tuple[float, float, str]:
    """Sort ascending: higher score first, then lower cost, then stable ID."""
    return (-score, cost_usd, candidate_id)


class FamilyQuota(BaseModel):
    model_config = ConfigDict(frozen=True)

    max_per_family: int = Field(default=2, ge=1)


def enforce_family_quota(ordered_ids: list[tuple[str, str]], quota: FamilyQuota, limit: int = 10) -> list[str]:
    """ordered_ids is (candidate_id, mechanism_family) already ranked."""
    picked: list[str] = []
    counts: dict[str, int] = {}
    for candidate_id, family in ordered_ids:
        if len(picked) >= limit:
            break
        if counts.get(family, 0) >= quota.max_per_family:
            continue
        counts[family] = counts.get(family, 0) + 1
        picked.append(candidate_id)
    return picked
