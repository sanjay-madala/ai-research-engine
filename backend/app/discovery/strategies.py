"""Seven discovery search strategies (spec section 7.1).

Each strategy has a trigger (``applies``) and a required pre-shortlist check
(``evaluate``). A hit is shortlistable only when every check passes; unknown
evidence blocks rather than silently passes.
"""

from __future__ import annotations

from typing import Protocol

from app.discovery.models import (
    CheckStatus,
    DiscoverySignals,
    PreShortlistCheck,
    StrategyHit,
)
from app.domain.types import StrategyName


def _check(
    code: str, requirement: str, status: CheckStatus, detail: str = ""
) -> PreShortlistCheck:
    return PreShortlistCheck(code=code, requirement=requirement, status=status, detail=detail)


def _tri_state(value: bool | None, *, true: CheckStatus = CheckStatus.PASS) -> CheckStatus:
    if value is None:
        return CheckStatus.UNKNOWN
    return true if value else CheckStatus.FAIL


class Strategy(Protocol):
    name: StrategyName

    def applies(self, signals: DiscoverySignals) -> bool: ...

    def evaluate(self, signals: DiscoverySignals) -> StrategyHit | None: ...


def _hit(
    strategy: StrategyName,
    signals: DiscoverySignals,
    rationale: str,
    checks: list[PreShortlistCheck],
) -> StrategyHit:
    return StrategyHit(
        strategy=strategy,
        claim_ids=signals.claim_ids,
        objection_codes=signals.objection_codes,
        rationale=rationale,
        checks=tuple(checks),
    )


class ChangedFeasibility:
    name = StrategyName.CHANGED_FEASIBILITY

    def applies(self, signals: DiscoverySignals) -> bool:
        repricing = signals.repricing
        return repricing is not None and repricing.current_amount < repricing.original_amount

    def evaluate(self, signals: DiscoverySignals) -> StrategyHit | None:
        repricing = signals.repricing
        if repricing is None or not self.applies(signals):
            return None
        quality = _tri_state(repricing.quality_equivalent)
        bottleneck = (
            _check(
                "remaining_bottleneck_identified",
                "Identify the remaining bottlenecks after repricing.",
                CheckStatus.PASS,
                repricing.remaining_bottleneck,
            )
            if repricing.remaining_bottleneck
            else _check(
                "remaining_bottleneck_identified",
                "Identify the remaining bottlenecks after repricing.",
                CheckStatus.UNKNOWN,
                "no bottleneck analysis supplied",
            )
        )
        return _hit(
            self.name,
            signals,
            (
                f"{repricing.resource} requirement moved from {repricing.original_amount:g} to "
                f"{repricing.current_amount:g}; reprice the original workload before shortlisting."
            ),
            [
                _check(
                    "repriced_at_equivalent_quality",
                    "Reprice the original workload at equivalent quality.",
                    quality,
                ),
                bottleneck,
            ],
        )


class ComplementaryWeaknesses:
    name = StrategyName.COMPLEMENTARY_WEAKNESSES

    REQUIRED_CONTROLS = ("a_only", "b_only", "combined")

    def applies(self, signals: DiscoverySignals) -> bool:
        return signals.capability_pairing is not None

    def evaluate(self, signals: DiscoverySignals) -> StrategyHit | None:
        pairing = signals.capability_pairing
        if pairing is None:
            return None
        missing = [c for c in self.REQUIRED_CONTROLS if c not in pairing.controls]
        controls = (
            _check(
                "controls",
                "Run A-only, B-only and combined controls.",
                CheckStatus.PASS,
            )
            if not missing
            else _check(
                "controls",
                "Run A-only, B-only and combined controls.",
                CheckStatus.FAIL,
                f"missing controls: {', '.join(missing)}",
            )
        )
        overhead = (
            _check(
                "overhead_verified",
                "Measure the overhead of combining the two methods.",
                CheckStatus.PASS,
            )
            if pairing.overhead_measured
            else _check(
                "overhead_verified",
                "Measure the overhead of combining the two methods.",
                CheckStatus.UNKNOWN if pairing.overhead_measured is None else CheckStatus.FAIL,
            )
        )
        return _hit(
            self.name,
            signals,
            (
                f"A lacks '{pairing.missing_capability}' while B measures "
                f"'{pairing.measured_output}'; verify B's own limits before shortlisting."
            ),
            [
                _check(
                    "interfaces_verified",
                    "Verify the interfaces between A and B.",
                    _tri_state(pairing.interfaces_verified),
                ),
                _check(
                    "assumptions_verified",
                    "Verify B's assumptions hold in A's setting.",
                    _tri_state(pairing.assumptions_verified),
                ),
                overhead,
                controls,
            ],
        )


class DomainTransfer:
    name = StrategyName.DOMAIN_TRANSFER

    def applies(self, signals: DiscoverySignals) -> bool:
        transfer = signals.transfer
        return transfer is not None and bool(transfer.operation)

    def evaluate(self, signals: DiscoverySignals) -> StrategyHit | None:
        transfer = signals.transfer
        if transfer is None or not self.applies(signals):
            return None
        unmapped = [c for c in transfer.constraints if c not in transfer.constraint_mapping]
        if not transfer.constraints:
            constraint_check = _check(
                "constraints_mapped",
                "Carry every constraint into the target domain.",
                CheckStatus.PASS,
                "no constraints declared",
            )
        elif unmapped:
            constraint_check = _check(
                "constraints_mapped",
                "Carry every constraint into the target domain.",
                CheckStatus.FAIL,
                ", ".join(unmapped),
            )
        else:
            constraint_check = _check(
                "constraints_mapped",
                "Carry every constraint into the target domain.",
                CheckStatus.PASS,
                ", ".join(transfer.constraint_mapping.values()),
            )
        rationale = (
            f"Search '{transfer.operation}' by operation and constraints after removing "
            "field-specific words."
            if not transfer.constraints
            else (
                f"Search '{transfer.operation}' under constraints "
                f"({', '.join(transfer.constraints)}) after removing field-specific words."
            )
        )
        return _hit(
            self.name,
            signals,
            rationale,
            [
                _check(
                    "field_terms_removed",
                    "State the field-specific words that were removed.",
                    CheckStatus.PASS if transfer.field_specific_terms else CheckStatus.UNKNOWN,
                    ", ".join(transfer.field_specific_terms),
                ),
                constraint_check,
                _check(
                    "what_maps",
                    "Specify what maps to the target domain.",
                    CheckStatus.PASS if transfer.mapped_components else CheckStatus.FAIL,
                    ", ".join(transfer.mapped_components),
                ),
                _check(
                    "what_breaks",
                    "Specify what breaks in the target domain.",
                    CheckStatus.PASS if transfer.breaking_components else CheckStatus.UNKNOWN,
                    ", ".join(transfer.breaking_components),
                ),
                _check(
                    "target_domain_baseline",
                    "Name an existing target-domain baseline.",
                    CheckStatus.PASS if transfer.target_domain_baseline else CheckStatus.FAIL,
                    transfer.target_domain_baseline or "none named",
                ),
            ],
        )


class ScaleDependence:
    name = StrategyName.SCALE_DEPENDENCE

    def applies(self, signals: DiscoverySignals) -> bool:
        scale = signals.scale
        return scale is not None and len(scale.scales_supported) < 3

    def evaluate(self, signals: DiscoverySignals) -> StrategyHit | None:
        scale = signals.scale
        if scale is None or not self.applies(signals):
            return None
        if scale.planned_sweep_points >= 3:
            sweep = _check(
                "scaling_sweep",
                "Define a minimum three-point scaling sweep or justify a cheaper falsification.",
                CheckStatus.PASS,
                f"{scale.planned_sweep_points} planned points",
            )
        elif scale.cheaper_falsification:
            sweep = _check(
                "scaling_sweep",
                "Define a minimum three-point scaling sweep or justify a cheaper falsification.",
                CheckStatus.PASS,
                scale.cheaper_falsification,
            )
        else:
            sweep = _check(
                "scaling_sweep",
                "Define a minimum three-point scaling sweep or justify a cheaper falsification.",
                CheckStatus.FAIL,
                f"{len(scale.scales_supported)} scale(s) supported, no sweep plan",
            )
        return _hit(
            self.name,
            signals,
            (
                f"'{scale.effect}' is supported at {len(scale.scales_supported)} scale(s); "
                "the trend may not hold beyond them."
            ),
            [sweep],
        )


class TheoreticalBridge:
    name = StrategyName.THEORETICAL_BRIDGE

    def applies(self, signals: DiscoverySignals) -> bool:
        bridge = signals.proof_bridge
        return bridge is not None and bool(bridge.proof_gap) and bool(bridge.theorem_assumptions)

    def evaluate(self, signals: DiscoverySignals) -> StrategyHit | None:
        bridge = signals.proof_bridge
        if bridge is None or not self.applies(signals):
            return None
        unmapped = [a for a in bridge.theorem_assumptions if a not in bridge.mapped_assumptions]
        mapping = (
            _check(
                "assumption_mapping",
                "Map each theorem assumption explicitly.",
                CheckStatus.PASS if not unmapped else CheckStatus.FAIL,
                ", ".join(unmapped),
            )
        )
        if not bridge.counterexample_searched:
            counterexample = _check(
                "counterexample_search",
                "Seek a counterexample to the bridge.",
                CheckStatus.UNKNOWN,
                "no counterexample search recorded",
            )
        elif bridge.counterexample:
            counterexample = _check(
                "counterexample_search",
                "Seek a counterexample to the bridge.",
                CheckStatus.FAIL,
                bridge.counterexample,
            )
        else:
            counterexample = _check(
                "counterexample_search",
                "Seek a counterexample to the bridge.",
                CheckStatus.PASS,
            )
        review = _tri_state(bridge.expert_proof_review)
        return _hit(
            self.name,
            signals,
            f"Proof gap '{bridge.proof_gap}' matches a theorem with compatible assumptions.",
            [
                mapping,
                counterexample,
                _check("expert_proof_review", "Require expert proof review.", review),
            ],
        )


class UnexpectedNegativeResult:
    name = StrategyName.UNEXPECTED_NEGATIVE_RESULT

    def applies(self, signals: DiscoverySignals) -> bool:
        result = signals.negative_result
        return result is not None and (result.consistent_reversal or result.anomalous_ablation)

    def evaluate(self, signals: DiscoverySignals) -> StrategyHit | None:
        result = signals.negative_result
        if result is None or not self.applies(signals):
            return None

        def artefact_check(code: str, requirement: str, value: bool | None) -> PreShortlistCheck:
            if value is None:
                return _check(code, requirement, CheckStatus.UNKNOWN)
            if value:
                return _check(code, requirement, CheckStatus.PASS)
            return _check(code, requirement, CheckStatus.FAIL, "pattern may be an artefact")

        reason = "reversal" if result.consistent_reversal else "anomalous ablation"
        return _hit(
            self.name,
            signals,
            f"Consistent {reason} observed; check variance, selection and reporting first.",
            [
                artefact_check("variance_checked", "Check variance.", result.variance_checked),
                artefact_check("selection_checked", "Check selection.", result.selection_checked),
                artefact_check(
                    "reporting_artefact_checked",
                    "Check reporting artefacts.",
                    result.reporting_artefact_checked,
                ),
            ],
        )


class DisagreementAcrossStudies:
    name = StrategyName.DISAGREEMENT_ACROSS_STUDIES

    @staticmethod
    def _endpoints_match(a: str, b: str) -> bool:
        return a.strip().lower() == b.strip().lower()

    def applies(self, signals: DiscoverySignals) -> bool:
        disagreement = signals.disagreement
        if disagreement is None:
            return False
        opposing = (
            disagreement.effect_a * disagreement.effect_b < 0
            and disagreement.effect_a != 0
            and disagreement.effect_b != 0
        )
        return opposing and self._endpoints_match(
            disagreement.claim_a_endpoint, disagreement.claim_b_endpoint
        )

    def evaluate(self, signals: DiscoverySignals) -> StrategyHit | None:
        disagreement = signals.disagreement
        if disagreement is None or not self.applies(signals):
            return None
        if disagreement.tasks_compatible is None:
            tasks = _check("tasks_not_pooled", "Do not pool incompatible tasks.", CheckStatus.UNKNOWN)
        elif disagreement.tasks_compatible:
            tasks = _check("tasks_not_pooled", "Do not pool incompatible tasks.", CheckStatus.PASS)
        else:
            tasks = _check(
                "tasks_not_pooled",
                "Do not pool incompatible tasks.",
                CheckStatus.FAIL,
                "tasks are incompatible; analyse them separately",
            )
        return _hit(
            self.name,
            signals,
            (
                f"Opposing effects ({disagreement.effect_a:g} vs {disagreement.effect_b:g}) on "
                f"'{disagreement.claim_a_endpoint}'; isolate a moderator before pooling."
            ),
            [
                _check(
                    "units_normalized",
                    "Normalize units before comparing.",
                    _tri_state(disagreement.units_normalized),
                ),
                _check(
                    "moderator_isolated",
                    "Isolate a moderator.",
                    CheckStatus.PASS
                    if disagreement.moderator
                    else CheckStatus.UNKNOWN,
                    disagreement.moderator or "no moderator proposed",
                ),
                tasks,
            ],
        )


STRATEGIES: tuple[Strategy, ...] = (
    ChangedFeasibility(),
    ComplementaryWeaknesses(),
    DomainTransfer(),
    ScaleDependence(),
    TheoreticalBridge(),
    UnexpectedNegativeResult(),
    DisagreementAcrossStudies(),
)


def run_strategies(signals: DiscoverySignals) -> tuple[StrategyHit, ...]:
    """Evaluate every strategy in registry order and keep the triggered hits."""
    hits: list[StrategyHit] = []
    for strategy in STRATEGIES:
        hit = strategy.evaluate(signals)
        if hit is not None:
            hits.append(hit)
    return tuple(hits)
