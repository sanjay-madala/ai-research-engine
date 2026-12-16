from __future__ import annotations

import uuid

from app.discovery.priority import PriorityInput, prioritize
from app.domain.types import Candidate, Factor, Provenance, ScoreBand, StrategyName
from app.shared.scoring import Eligibility, compute_score

STRONG = {f: 4 for f in Factor}
PROJECT = uuid.uuid4()
SNAPSHOT = uuid.uuid4()


def _cid(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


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


def _candidate(candidate_id: str, ratings: dict[Factor, int | None]) -> Candidate:
    return Candidate(
        id=uuid.uuid5(uuid.NAMESPACE_URL, candidate_id),
        project_id=PROJECT,
        actor="fixture",
        provenance=Provenance(source="fixture"),
        snapshot_id=SNAPSHOT,
        strategy=StrategyName.CHANGED_FEASIBILITY,
        source_claim_ids=(uuid.uuid4(),),
        objection_ids=(),
        proposed_change="reprice the workload",
        counterargument="quality may drop",
        prediction="cost falls at equal accuracy",
        failure_condition="accuracy drops",
        primary_metric="accuracy",
        score_factors=ratings,
    )


def _item(candidate_id: str = "c1", family: str = "memory", **overrides: object) -> PriorityInput:
    ratings = overrides.pop("ratings", dict(STRONG))
    base: dict[str, object] = {
        "candidate": _candidate(candidate_id, ratings),  # type: ignore[arg-type]
        "mechanism_family": family,
        "eligibility": _gate(),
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
    assert result.triage[0].candidate_id == _cid("c1")
    assert "feasible_measurement" in result.triage[0].reason


def test_equivalent_prior_work_is_suppressed() -> None:
    result = prioritize((_item(eligibility=_gate(equivalent_prior_work=True)),))
    assert result.ranked == ()
    assert result.suppressed[0].candidate_id == _cid("c1")
    assert "prior" in result.suppressed[0].reason.lower()


def test_deliberate_replication_routes_to_separate_list() -> None:
    result = prioritize((_item(eligibility=_gate(deliberate_replication=True)),))
    assert result.ranked == ()
    assert result.replication[0].candidate_id == _cid("c1")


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
    assert [r.candidate_id for r in result.unconstrained] == [_cid("cheap"), _cid("pricey"), _cid("weak")]


def test_family_quota_limits_first_ten_but_unconstrained_is_logged() -> None:
    items = tuple(_item(f"c{i}", family="memory") for i in range(3)) + (
        _item("d1", family="compression"),
    )
    result = prioritize(items)
    assert [r.candidate_id for r in result.ranked].count(_cid("c2")) == 0
    assert len(result.unconstrained) == 4
    assert {r.candidate_id for r in result.ranked} == {_cid("c0"), _cid("c1"), _cid("d1")}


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


def test_ranked_candidate_carries_the_scoring_band() -> None:
    result = prioritize((_item(),))
    annotated = result.candidates[0]
    assert annotated.band is ScoreBand.PANEL_REVIEW
    assert annotated.band is result.ranked[0].score.band
    assert annotated.abstain_reason is None
    assert annotated.confidence_low == 100.0
    assert annotated.confidence_high == 100.0


def test_abstained_candidate_carries_the_specific_gate_reason() -> None:
    result = prioritize(
        (
            _item("dup", eligibility=_gate(equivalent_prior_work=True)),
            _item("thin", eligibility=_gate(feasible_measurement=False)),
            _item("repl", eligibility=_gate(deliberate_replication=True)),
        )
    )
    by_id = {str(c.id): c for c in result.candidates}
    dup = by_id[str(uuid.uuid5(uuid.NAMESPACE_URL, "dup"))]
    thin = by_id[str(uuid.uuid5(uuid.NAMESPACE_URL, "thin"))]
    repl = by_id[str(uuid.uuid5(uuid.NAMESPACE_URL, "repl"))]
    assert "equivalent prior work" in (dup.abstain_reason or "")
    assert "feasible_measurement" in (thin.abstain_reason or "")
    assert "replication" in (repl.abstain_reason or "")
    assert dup.band is ScoreBand.PANEL_REVIEW


def test_confidence_interval_equals_the_scoring_range() -> None:
    item = _item(ratings={**STRONG, Factor.FEASIBILITY: 2}, disputed=frozenset({Factor.FEASIBILITY}))
    result = prioritize((item,))
    annotated = result.candidates[0]
    expected = compute_score(item.candidate.score_factors, disputed=item.disputed)
    assert (annotated.confidence_low, annotated.confidence_high) == (
        expected.range_low,
        expected.range_high,
    )
    assert annotated.confidence_low is not None and expected.total is not None
    assert annotated.confidence_low < expected.total < annotated.confidence_high
