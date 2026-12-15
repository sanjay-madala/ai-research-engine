from __future__ import annotations

import uuid

from app.discovery.models import (
    CapabilityPairing,
    CheckStatus,
    DisagreementSignal,
    DiscoverySignals,
    NegativeResultSignal,
    ProofGapBridge,
    ResourceRepricing,
    ScaleEvidence,
    TransferMapping,
)
from app.discovery.strategies import STRATEGIES, run_strategies
from app.domain.types import ObjectionCode, StrategyName

CLAIMS = (uuid.uuid4(), uuid.uuid4())


def _signals(**overrides: object) -> DiscoverySignals:
    base: dict[str, object] = {"claim_ids": CLAIMS, "objection_codes": (ObjectionCode.STAT,)}
    base.update(overrides)
    return DiscoverySignals(**base)


def _hit(signals: DiscoverySignals, strategy: StrategyName):
    hits = [h for h in run_strategies(signals) if h.strategy is strategy]
    assert len(hits) == 1
    return hits[0]


def _statuses(hit) -> dict[str, CheckStatus]:
    return {check.code: check.status for check in hit.checks}


def test_seven_strategies_are_registered() -> None:
    assert [s.name for s in STRATEGIES] == list(StrategyName)


def test_no_signals_produce_no_hits() -> None:
    assert run_strategies(_signals()) == ()


def test_changed_feasibility_reprices_at_equivalent_quality() -> None:
    hit = _hit(
        _signals(
            repricing=ResourceRepricing(
                resource="gpu_hours",
                original_amount=400.0,
                current_amount=120.0,
                quality_equivalent=True,
                remaining_bottleneck="data licence",
            )
        ),
        StrategyName.CHANGED_FEASIBILITY,
    )
    assert hit.shortlistable()
    assert _statuses(hit) == {
        "repriced_at_equivalent_quality": CheckStatus.PASS,
        "remaining_bottleneck_identified": CheckStatus.PASS,
    }
    assert "400" in hit.rationale and "120" in hit.rationale


def test_changed_feasibility_needs_a_later_development() -> None:
    signals = _signals(
        repricing=ResourceRepricing(
            resource="gpu_hours", original_amount=100.0, current_amount=100.0, quality_equivalent=True
        )
    )
    assert run_strategies(signals) == ()


def test_changed_feasibility_fails_when_quality_not_equivalent() -> None:
    hit = _hit(
        _signals(
            repricing=ResourceRepricing(
                resource="wall_clock", original_amount=10.0, current_amount=4.0, quality_equivalent=False
            )
        ),
        StrategyName.CHANGED_FEASIBILITY,
    )
    assert _statuses(hit)["repriced_at_equivalent_quality"] is CheckStatus.FAIL
    assert not hit.shortlistable()


def test_changed_feasibility_unknown_bottleneck_is_not_shortlistable() -> None:
    hit = _hit(
        _signals(
            repricing=ResourceRepricing(
                resource="cost_usd", original_amount=50.0, current_amount=20.0, quality_equivalent=True
            )
        ),
        StrategyName.CHANGED_FEASIBILITY,
    )
    assert _statuses(hit)["remaining_bottleneck_identified"] is CheckStatus.UNKNOWN
    assert not hit.shortlistable()


def test_complementary_weaknesses_requires_all_three_controls() -> None:
    hit = _hit(
        _signals(
            capability_pairing=CapabilityPairing(
                missing_capability="long context",
                measured_output="compression ratio 4x",
                interfaces_verified=True,
                assumptions_verified=True,
                overhead_measured=True,
                controls=("a_only", "b_only"),
            )
        ),
        StrategyName.COMPLEMENTARY_WEAKNESSES,
    )
    statuses = _statuses(hit)
    assert statuses["controls"] is CheckStatus.FAIL
    assert "combined" in hit.checks[-1].detail
    assert not hit.shortlistable()


def test_complementary_weaknesses_passes_with_full_controls() -> None:
    hit = _hit(
        _signals(
            capability_pairing=CapabilityPairing(
                missing_capability="long context",
                measured_output="compression ratio 4x",
                interfaces_verified=True,
                assumptions_verified=True,
                overhead_measured=True,
                controls=("a_only", "b_only", "combined"),
            )
        ),
        StrategyName.COMPLEMENTARY_WEAKNESSES,
    )
    assert hit.shortlistable()


def test_domain_transfer_requires_mapping_breakage_and_baseline() -> None:
    hit = _hit(
        _signals(
            transfer=TransferMapping(
                operation="iterative refinement",
                constraints=("bounded memory",),
                constraint_mapping={"bounded memory": "streaming updates"},
                field_specific_terms=("protein folding",),
                mapped_components=("refinement loop",),
                breaking_components=(),
                target_domain_baseline=None,
            )
        ),
        StrategyName.DOMAIN_TRANSFER,
    )
    statuses = _statuses(hit)
    assert statuses["what_maps"] is CheckStatus.PASS
    assert statuses["constraints_mapped"] is CheckStatus.PASS
    assert statuses["what_breaks"] is CheckStatus.UNKNOWN
    assert statuses["target_domain_baseline"] is CheckStatus.FAIL


def test_domain_transfer_matches_by_operation_and_constraints() -> None:
    unmapped = _hit(
        _signals(
            transfer=TransferMapping(
                operation="iterative refinement",
                constraints=("bounded memory", "no labels"),
            )
        ),
        StrategyName.DOMAIN_TRANSFER,
    )
    assert _statuses(unmapped)["constraints_mapped"] is CheckStatus.FAIL
    assert "bounded memory" in unmapped.checks[1].detail
    assert "bounded memory" in unmapped.rationale


def test_scale_dependence_needs_three_point_sweep_or_falsification() -> None:
    blocked = _hit(
        _signals(scale=ScaleEvidence(effect="memory gain", scales_supported=("7b",), planned_sweep_points=1)),
        StrategyName.SCALE_DEPENDENCE,
    )
    assert _statuses(blocked)["scaling_sweep"] is CheckStatus.FAIL

    justified = _hit(
        _signals(
            scale=ScaleEvidence(
                effect="memory gain",
                scales_supported=("7b",),
                planned_sweep_points=0,
                cheaper_falsification="test the failure mode at one scale",
            )
        ),
        StrategyName.SCALE_DEPENDENCE,
    )
    assert _statuses(justified)["scaling_sweep"] is CheckStatus.PASS


def test_scale_dependence_does_not_trigger_when_effect_already_spans_scales() -> None:
    signals = _signals(
        scale=ScaleEvidence(effect="memory gain", scales_supported=("7b", "13b", "70b"), planned_sweep_points=3)
    )
    assert run_strategies(signals) == ()


def test_theoretical_bridge_maps_assumptions_and_seeks_counterexample() -> None:
    hit = _hit(
        _signals(
            proof_bridge=ProofGapBridge(
                proof_gap="no convergence bound",
                theorem_assumptions=("lipschitz", "bounded variance"),
                mapped_assumptions={"lipschitz": "holds for the encoder"},
                counterexample_searched=True,
                counterexample=None,
                expert_proof_review=None,
            )
        ),
        StrategyName.THEORETICAL_BRIDGE,
    )
    statuses = _statuses(hit)
    assert statuses["assumption_mapping"] is CheckStatus.FAIL
    assert statuses["counterexample_search"] is CheckStatus.PASS
    assert statuses["expert_proof_review"] is CheckStatus.UNKNOWN
    assert "bounded variance" in hit.checks[0].detail


def test_theoretical_bridge_found_counterexample_blocks() -> None:
    hit = _hit(
        _signals(
            proof_bridge=ProofGapBridge(
                proof_gap="no convergence bound",
                theorem_assumptions=("lipschitz",),
                mapped_assumptions={"lipschitz": "holds"},
                counterexample_searched=True,
                counterexample="a linear counterexample",
                expert_proof_review=True,
            )
        ),
        StrategyName.THEORETICAL_BRIDGE,
    )
    assert _statuses(hit)["counterexample_search"] is CheckStatus.FAIL
    assert not hit.shortlistable()


def test_unexpected_negative_result_checks_artefacts_first() -> None:
    hit = _hit(
        _signals(
            negative_result=NegativeResultSignal(
                consistent_reversal=True,
                anomalous_ablation=False,
                variance_checked=True,
                selection_checked=True,
                reporting_artefact_checked=False,
            )
        ),
        StrategyName.UNEXPECTED_NEGATIVE_RESULT,
    )
    statuses = _statuses(hit)
    assert statuses["variance_checked"] is CheckStatus.PASS
    assert statuses["selection_checked"] is CheckStatus.PASS
    assert statuses["reporting_artefact_checked"] is CheckStatus.FAIL


def test_unexpected_negative_result_needs_reversal_or_anomaly() -> None:
    signals = _signals(
        negative_result=NegativeResultSignal(
            consistent_reversal=False,
            anomalous_ablation=False,
            variance_checked=True,
            selection_checked=True,
            reporting_artefact_checked=True,
        )
    )
    assert run_strategies(signals) == ()


def test_disagreement_requires_compatible_endpoints_and_opposing_effects() -> None:
    hit = _hit(
        _signals(
            disagreement=DisagreementSignal(
                claim_a_endpoint="Accuracy",
                claim_b_endpoint="accuracy ",
                effect_a=0.08,
                effect_b=-0.05,
                units_normalized=True,
                moderator="sequence length",
                tasks_compatible=True,
            )
        ),
        StrategyName.DISAGREEMENT_ACROSS_STUDIES,
    )
    assert hit.shortlistable()


def test_disagreement_ignores_same_direction_or_incompatible_endpoints() -> None:
    same_direction = _signals(
        disagreement=DisagreementSignal(
            claim_a_endpoint="accuracy", claim_b_endpoint="accuracy", effect_a=0.08, effect_b=0.04
        )
    )
    different_endpoint = _signals(
        disagreement=DisagreementSignal(
            claim_a_endpoint="accuracy", claim_b_endpoint="latency", effect_a=0.08, effect_b=-0.05
        )
    )
    assert run_strategies(same_direction) == ()
    assert run_strategies(different_endpoint) == ()


def test_disagreement_blocks_pooling_incompatible_tasks() -> None:
    hit = _hit(
        _signals(
            disagreement=DisagreementSignal(
                claim_a_endpoint="accuracy",
                claim_b_endpoint="accuracy",
                effect_a=0.08,
                effect_b=-0.05,
                units_normalized=False,
                moderator=None,
                tasks_compatible=False,
            )
        ),
        StrategyName.DISAGREEMENT_ACROSS_STUDIES,
    )
    statuses = _statuses(hit)
    assert statuses["units_normalized"] is CheckStatus.FAIL
    assert statuses["moderator_isolated"] is CheckStatus.UNKNOWN
    assert statuses["tasks_not_pooled"] is CheckStatus.FAIL
    assert not hit.shortlistable()


def test_hit_carries_claims_and_objections() -> None:
    hit = _hit(
        _signals(
            repricing=ResourceRepricing(
                resource="cost_usd", original_amount=9.0, current_amount=3.0, quality_equivalent=True,
                remaining_bottleneck="none",
            )
        ),
        StrategyName.CHANGED_FEASIBILITY,
    )
    assert hit.claim_ids == CLAIMS
    assert hit.objection_codes == (ObjectionCode.STAT,)
