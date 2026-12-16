from __future__ import annotations

import uuid

import pytest

from app.domain.types import (
    DecisionCategory,
    DecisionLabelSource,
    Provenance,
    SourceVersionState,
    Version,
)
from app.ingest.coverage import (
    IntakeRecord,
    benchmark_eligible,
    build_coverage_report,
    normalize_decision,
    primary_rejection_cohort,
)


def _record(**overrides: object) -> IntakeRecord:
    base: dict[str, object] = {
        "record_id": "rec-1",
        "year": 2019,
        "domain": "nlp",
        "decision": DecisionCategory.PEER_REVIEWED_REJECTION,
        "label_source": DecisionLabelSource.VENUE_VERIFIED,
        "venue_verified": True,
        "has_code": True,
        "exclusion_reason": None,
    }
    base.update(overrides)
    return IntakeRecord(**base)  # type: ignore[arg-type]


def test_absent_acceptance_record_is_not_inferred_as_rejection() -> None:
    decision, _ = normalize_decision(None, has_reviews=True, venue_verified=False)

    assert decision is DecisionCategory.UNKNOWN


def test_explicit_decisions_map_to_separate_categories() -> None:
    cases = {
        "Reject": DecisionCategory.PEER_REVIEWED_REJECTION,
        "Reject (Poster)": DecisionCategory.PEER_REVIEWED_REJECTION,
        "Desk Reject": DecisionCategory.DESK_REJECTION,
        "Withdrawn by authors": DecisionCategory.WITHDRAWAL,
        "Accept (Oral)": DecisionCategory.ACCEPTANCE,
        "something new": DecisionCategory.UNKNOWN,
    }

    for original, expected in cases.items():
        decision, _ = normalize_decision(original, has_reviews=True, venue_verified=False)
        assert decision is expected, original


def test_label_source_is_kept_separate() -> None:
    _, reported = normalize_decision("Reject", has_reviews=True, venue_verified=False)
    _, verified = normalize_decision("Reject", has_reviews=True, venue_verified=True)

    assert reported is DecisionLabelSource.DATASET_REPORTED
    assert verified is DecisionLabelSource.VENUE_VERIFIED


def test_primary_cohort_keeps_only_verified_peer_reviewed_rejections() -> None:
    records = [
        _record(record_id="ok"),
        _record(record_id="unverified", venue_verified=False),
        _record(record_id="withdrawn", decision=DecisionCategory.WITHDRAWAL),
        _record(record_id="desk", decision=DecisionCategory.DESK_REJECTION),
        _record(record_id="accepted", decision=DecisionCategory.ACCEPTANCE),
        _record(record_id="excluded", exclusion_reason="rights_denied"),
    ]

    cohort = primary_rejection_cohort(records)

    assert [record.record_id for record in cohort] == ["ok"]


def test_coverage_report_counts_and_sums_to_intake() -> None:
    records = [
        _record(record_id="a", year=2018, domain="nlp"),
        _record(record_id="b", year=2019, domain="cv"),
        _record(record_id="c", year=2019, domain="cv", decision=DecisionCategory.ACCEPTANCE),
        _record(
            record_id="d",
            year=2021,
            domain="rl",
            decision=DecisionCategory.DESK_REJECTION,
            has_code=False,
        ),
        _record(record_id="e", year=2022, domain="nlp", exclusion_reason="rights_denied"),
    ]

    report = build_coverage_report(records)

    assert report.intake == 5
    assert sum(report.dispositions.values()) == report.intake
    assert report.dispositions["peer_reviewed_rejection"] == 2
    assert report.dispositions["acceptance"] == 1
    assert report.dispositions["desk_rejection"] == 1
    assert report.dispositions["excluded"] == 1
    assert report.exclusions == {"rights_denied": 1}
    assert report.by_year == {2018: 1, 2019: 2, 2021: 1, 2022: 1}
    assert report.by_domain == {"nlp": 2, "cv": 2, "rl": 1}
    assert report.by_code_availability == {True: 4, False: 1}


def test_every_exclusion_has_a_reason() -> None:
    with pytest.raises(ValueError, match="exclusion"):
        build_coverage_report([_record(exclusion_reason="")])


def test_unknown_year_stays_unknown() -> None:
    report = build_coverage_report(
        [_record(record_id="a", year=None), _record(record_id="b", year=2019)]
    )

    assert report.by_year == {2019: 1, None: 1}


def test_empty_intake_is_valid() -> None:
    report = build_coverage_report([])

    assert report.intake == 0
    assert report.dispositions == {}
    report.validate()


def _version(state: SourceVersionState, revision: str) -> Version:
    return Version(
        project_id=uuid.uuid4(),
        actor="curator",
        provenance=Provenance(source="fixture"),
        work_id=uuid.uuid4(),
        source="hf_seed",
        external_id="paper-1",
        source_revision=revision,
        digest="a" * 64,
        state=state,
    )


def test_benchmark_eligible_keeps_only_verified_versions() -> None:
    verified = _version(SourceVersionState.VERIFIED, "v1")
    quarantined = _version(SourceVersionState.QUARANTINED, "v2")

    assert benchmark_eligible([quarantined, verified]) == [verified]
