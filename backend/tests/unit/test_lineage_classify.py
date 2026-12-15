from __future__ import annotations

import uuid

from app.domain.types import ClaimType, VersionClaimStatus
from app.lineage.classify import ClaimView, classify_claim_pair, compare_versions


def _claim(text: str, **overrides: object) -> ClaimView:
    base: dict[str, object] = {"claim_id": uuid.uuid4(), "text": text}
    base.update(overrides)
    return ClaimView(**base)  # type: ignore[arg-type]


def test_retained_when_the_claim_is_unchanged() -> None:
    earlier = _claim("Gated encoders reduce latency by 10 ms on ImageNet.")
    later = _claim("Gated encoders reduce latency by 10 ms on ImageNet.")
    difference = classify_claim_pair(earlier, later)
    assert difference.status == VersionClaimStatus.RETAINED
    assert difference.field_differences == ()


def test_corrected_when_a_reported_value_changes() -> None:
    earlier = _claim("The method improves accuracy by 2.5 pp.")
    later = _claim("The method improves accuracy by 1.5 pp.")
    difference = classify_claim_pair(earlier, later)
    assert difference.status == VersionClaimStatus.CORRECTED
    numbers = [d for d in difference.field_differences if d.field == "numbers"]
    assert numbers and numbers[0].earlier == "2.5" and numbers[0].later == "1.5"


def test_corrected_when_the_comparator_changes() -> None:
    earlier = _claim("The method beats the baseline.", comparator="baseline")
    later = _claim("The method beats the tuned baseline.", comparator="tuned baseline")
    difference = classify_claim_pair(earlier, later)
    assert difference.status == VersionClaimStatus.CORRECTED
    assert any(d.field == "comparator" for d in difference.field_differences)


def test_contradicted_when_the_direction_flips() -> None:
    earlier = _claim("Gating improves accuracy on ImageNet.")
    later = _claim("Gating degrades accuracy on ImageNet.")
    assert classify_claim_pair(earlier, later).status == VersionClaimStatus.CONTRADICTED


def test_narrowed_when_scope_shrinks() -> None:
    earlier = _claim("The method improves accuracy on ImageNet.")
    later = _claim("The method improves accuracy on ImageNet only for small models.")
    assert classify_claim_pair(earlier, later).status == VersionClaimStatus.NARROWED


def test_extended_when_scope_grows() -> None:
    earlier = _claim("The method improves accuracy on ImageNet.")
    later = _claim("The method improves accuracy on ImageNet across additional datasets.")
    assert classify_claim_pair(earlier, later).status == VersionClaimStatus.EXTENDED


def test_more_datasets_is_an_extension_not_a_correction() -> None:
    earlier = _claim("Accuracy improves on 3 datasets.")
    later = _claim("Accuracy improves on 10 datasets.")
    assert classify_claim_pair(earlier, later).status == VersionClaimStatus.EXTENDED


def test_mixed_signals_are_uncertain() -> None:
    earlier = _claim("The method improves accuracy on ImageNet.")
    later = _claim("The method may improve accuracy across additional datasets only for small models.")
    assert classify_claim_pair(earlier, later).status == VersionClaimStatus.UNCERTAIN


def test_dropped_claim_is_absent_but_remains_open() -> None:
    earlier = _claim("Ablation shows the gate matters.")
    report = compare_versions([earlier], [])
    difference = report.differences[0]
    assert difference.status == VersionClaimStatus.ABSENT
    assert difference.later_claim_id is None
    assert difference.remains_open


def test_new_claims_are_reported_as_added() -> None:
    earlier = _claim("Gated encoders reduce latency.")
    added = _claim("Sparse attention saves memory on long sequences.")
    report = compare_versions([earlier], [added])
    assert report.added_claim_ids == (added.claim_id,)


def test_supporting_spans_from_both_versions_are_kept() -> None:
    early_span, late_span = uuid.uuid4(), uuid.uuid4()
    earlier = _claim("Accuracy improves by 2 pp.", evidence_span_ids=(early_span,))
    later = _claim("Accuracy improves by 3 pp.", evidence_span_ids=(late_span,))
    difference = classify_claim_pair(earlier, later)
    assert set(difference.supporting_span_ids) == {early_span, late_span}


def test_claims_are_matched_to_their_best_counterpart() -> None:
    earlier_a = _claim("Gated encoders reduce latency by 10 ms.")
    earlier_b = _claim("Sparse attention saves memory on long inputs.")
    later_a = _claim("Gated encoders reduce latency by 12 ms.")
    later_b = _claim("Sparse attention saves memory on long sequences.")
    report = compare_versions([earlier_a, earlier_b], [later_a, later_b])
    matched = {d.earlier_claim_id: d.later_claim_id for d in report.differences}
    assert matched[earlier_a.claim_id] == later_a.claim_id
    assert matched[earlier_b.claim_id] == later_b.claim_id
    assert report.added_claim_ids == ()


def test_claim_type_is_part_of_the_field_difference() -> None:
    earlier = _claim("Scaling helps.", claim_type=ClaimType.CONJECTURE)
    later = _claim("Scaling helps.", claim_type=ClaimType.OBSERVATION)
    difference = classify_claim_pair(earlier, later)
    assert difference.status == VersionClaimStatus.CORRECTED
    assert any(d.field == "claim_type" for d in difference.field_differences)


def test_missing_sample_size_is_not_treated_as_unchanged() -> None:
    earlier = _claim("Accuracy improves on 3 datasets.")
    later = _claim("Accuracy improves on ImageNet.")
    assert classify_claim_pair(earlier, later).status == VersionClaimStatus.UNCERTAIN
