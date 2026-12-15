from __future__ import annotations

from app.discovery.priority import PriorityInput, prioritize
from app.domain.types import Factor, ScoreBand
from app.shared.scoring import Eligibility

STRONG = {f: 4 for f in Factor}


def _gate(**overrides: bool) -> Eligibility:
    base: dict[str, bool] = {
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


def _item(candidate_id: str = "c1", family: str = "memory", **overrides: object) -> PriorityInput:
    base: dict[str, object] = {
        "candidate_id": candidate_id,
        "mechanism_family": family,
        "eligibility": _gate(),
        "ratings": dict(STRONG),
        "cost_usd": 10.0,
    }
    base.update(overrides)
    return PriorityInput(**base)


def test_strong_candidate_is_ranked_in_panel_band() -> None:
    result = prioritize((_item(),))
    assert result.approves_spending is False
    assert len(result.ranked) == 1
    entry = result.ranked[0]
    assert entry.score.total == 100.0
    assert entry.score.band is ScoreBand.PANEL_REVIEW


def test_missing_gate_goes_to_triage_with_the_gate_named() -> None:
    result = prioritize((_item(eligibility=_gate(feasible_measurement=False)),))
    assert result.ranked == ()
    assert result.triage[0].candidate_id == "c1"
    assert "feasible_measurement" in result.triage[0].reason


def test_equivalent_prior_work_is_suppressed() -> None:
    result = prioritize((_item(eligibility=_gate(equivalent_prior_work=True)),))
    assert result.ranked == ()
    assert result.suppressed[0].candidate_id == "c1"
    assert "prior" in result.suppressed[0].reason.lower()


def test_deliberate_replication_routes_to_separate_list() -> None:
    result = prioritize((_item(eligibility=_gate(deliberate_replication=True)),))
    assert result.ranked == ()
    assert result.replication[0].candidate_id == "c1"


def test_missing_rating_defers_to_adjudication() -> None:
    ratings = dict(STRONG)
    ratings[Factor.DISCRIMINATING_POWER] = None
    result = prioritize((_item(ratings=ratings),))
    assert result.ranked == ()
    assert "discriminating_power" in result.triage[0].reason


def test_ranking_uses_score_then_lower_cost_then_stable_id() -> None:
    weak = _item("weak", ratings={f: 2 for f in Factor})
    cheap = _item("cheap", cost_usd=5.0)
    pricey = _item("pricey", cost_usd=50.0)
    result = prioritize((weak, pricey, cheap))
    assert [r.candidate_id for r in result.unconstrained] == ["cheap", "pricey", "weak"]


def test_family_quota_limits_first_ten_but_unconstrained_is_logged() -> None:
    items = tuple(_item(f"c{i}", family="memory") for i in range(3)) + (
        _item("d1", family="compression"),
    )
    result = prioritize(items)
    assert [r.candidate_id for r in result.ranked].count("c2") == 0
    assert len(result.unconstrained) == 4
    assert {r.candidate_id for r in result.ranked} == {"c0", "c1", "d1"}


def test_disputed_factor_widens_the_uncertainty_range() -> None:
    result = prioritize(
        (_item(ratings={**STRONG, Factor.FEASIBILITY: 2}, disputed=frozenset({Factor.FEASIBILITY})),)
    )
    entry = result.ranked[0]
    assert entry.score.range_low is not None and entry.score.range_low < entry.score.total
    assert entry.score.range_high is not None and entry.score.range_high > entry.score.total


def test_a_perfect_score_still_cannot_approve_spending() -> None:
    result = prioritize((_item(),))
    assert result.approves_spending is False
    assert result.spending_requires == "research_director"
