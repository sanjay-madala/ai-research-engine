from __future__ import annotations

from app.domain.types import Factor, ScoreBand
from app.shared.scoring import (
    Eligibility,
    FamilyQuota,
    compute_score,
    eligible,
    enforce_family_quota,
    rank_key,
)

RATINGS = {
    Factor.IMPORTANCE: 4,
    Factor.EVIDENCE_QUALITY: 3,
    Factor.ENABLING_CHANGE: 3,
    Factor.DISTINCT_CONTRIBUTION: 2,
    Factor.DISCRIMINATING_POWER: 4,
    Factor.FEASIBILITY: 3,
    Factor.REPRODUCIBILITY: 3,
}


def test_worked_example_scores_80() -> None:
    result = compute_score(RATINGS)
    assert result.total == 80.0
    assert result.display == "80.0"
    assert result.band is ScoreBand.PANEL_REVIEW


def test_missing_rating_requires_adjudication() -> None:
    ratings = dict(RATINGS)
    ratings[Factor.FEASIBILITY] = None
    result = compute_score(ratings)
    assert result.total is None
    assert result.band is None
    assert "feasibility" in result.display


def test_disputed_factor_range_is_one_level_each_way() -> None:
    result = compute_score(RATINGS, disputed=frozenset({Factor.DISTINCT_CONTRIBUTION}))
    assert result.range_low == 76.25
    assert result.range_high == 83.75


def test_band_boundaries() -> None:
    assert compute_score({f: 3 for f in Factor}).band is ScoreBand.PANEL_REVIEW
    more = {f: 2 for f in Factor}
    more[Factor.IMPORTANCE] = 3
    assert compute_score(more).total == 55.0
    assert compute_score(more).band is ScoreBand.MORE_EVIDENCE
    below = dict(more)
    below[Factor.REPRODUCIBILITY] = 1
    assert compute_score(below).band is ScoreBand.ARCHIVE


def _gate(**overrides: bool) -> Eligibility:
    base = {
        "traceable_claims": True,
        "remaining_objection": True,
        "feasible_measurement": True,
        "applicable_permissions": True,
        "allowed_scope": True,
        "cost_estimate": True,
        "equivalent_prior_work": False,
    }
    base.update(overrides)
    return Eligibility(**base)


def test_prior_work_gate_closes_candidate_regardless_of_score() -> None:
    assert eligible(_gate())
    assert not eligible(_gate(equivalent_prior_work=True))


def test_deliberate_replication_is_routed_separately() -> None:
    assert not eligible(_gate(deliberate_replication=True))


def test_tie_break_is_lower_cost_then_stable_id() -> None:
    assert rank_key(80.0, 10.0, "b") < rank_key(80.0, 20.0, "a")
    assert rank_key(80.0, 10.0, "a") < rank_key(80.0, 10.0, "b")
    assert rank_key(81.0, 99.0, "z") < rank_key(80.0, 1.0, "a")


def test_family_quota_keeps_two_per_family_in_first_ten() -> None:
    ranked = [
        ("c1", "memory"),
        ("c2", "memory"),
        ("c3", "memory"),
        ("c4", "compression"),
        ("c5", "coordination"),
    ]
    assert enforce_family_quota(ranked, FamilyQuota()) == ["c1", "c2", "c4", "c5"]
