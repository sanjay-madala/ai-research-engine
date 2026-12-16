from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Literal

import pytest

from app.analysis.base import AnalysisReport, ObjectionCount
from app.analysis.report import build_report
from app.domain.types import (
    Claim,
    ClaimType,
    Criticism,
    DecisionCategory,
    DecisionLabelSource,
    EvidenceSpan,
    ObjectionCode,
    ObjectionState,
    Provenance,
    Submission,
    Version,
    Work,
)
from tests.support.memory_store import InMemoryStore

ACTOR = "analysis-test"
PROVENANCE = Provenance(source="unit-test")
FIXED_NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


async def add_paper(
    store: InMemoryStore,
    project_id: uuid.UUID,
    *,
    forum: str,
    year: int,
    venue: str = "ICLR",
    title: str | None = None,
) -> tuple[Work, Version, Submission]:
    work = await store.works.create(
        Work(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            canonical_id=forum,
            topic=title,
        )
    )
    version = await store.versions.create(
        Version(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            work_id=work.id,
            source="hf_seed_real",
            external_id=forum,
            source_revision="seed",
            digest="0" * 64,
        )
    )
    submission = await store.submissions.create(
        Submission(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            version_id=version.id,
            venue=venue,
            year=year,
            forum=forum,
            original_decision="Reject",
            normalized_decision=DecisionCategory.PEER_REVIEWED_REJECTION,
            label_source=DecisionLabelSource.DATASET_REPORTED,
        )
    )
    return work, version, submission


async def add_claim(store: InMemoryStore, project_id: uuid.UUID, version: Version) -> Claim:
    return await store.claims.create(
        Claim(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            version_id=version.id,
            claim_type=ClaimType.OBSERVATION,
            text="The method improves accuracy over the baseline.",
        )
    )


async def add_criticism(
    store: InMemoryStore,
    project_id: uuid.UUID,
    *,
    claim_ids: tuple[uuid.UUID, ...] = (),
    evidence_ids: tuple[uuid.UUID, ...] = (),
    taxonomy: tuple[ObjectionCode, ...] = (),
    severity: int = 2,
    agreement: int = 2,
    confidence: int = 2,
    status: ObjectionState = ObjectionState.UNRESOLVED,
    speaker: Literal["reviewer", "meta_review", "decision", "author", "curator", "engine"] = (
        "reviewer"
    ),
    source_note: str = "review-1#issue-1",
) -> Criticism:
    return await store.criticisms.create(
        Criticism(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            source_note=source_note,
            speaker_type=speaker,
            claim_ids=claim_ids,
            taxonomy=taxonomy,
            severity=severity,
            agreement=agreement,
            confidence=confidence,
            current_status=status,
            evidence_ids=evidence_ids,
        )
    )


async def test_totals_count_papers_with_submissions_and_reviewer_criticisms(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    _, version_a, _ = await add_paper(store, project_id, forum="paper-a", year=2020)
    _, version_b, _ = await add_paper(store, project_id, forum="paper-b", year=2021)
    await store.works.create(
        Work(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            canonical_id="no-submission",
        )
    )
    claim_a = await add_claim(store, project_id, version_a)
    claim_b = await add_claim(store, project_id, version_b)
    await add_criticism(store, project_id, claim_ids=(claim_a.id,))
    await add_criticism(store, project_id, claim_ids=(claim_a.id,), source_note="review-2#issue-1")
    await add_criticism(store, project_id, claim_ids=(claim_a.id,), speaker="meta_review")
    await add_criticism(store, project_id, claim_ids=(claim_a.id,), speaker="author")
    await add_criticism(store, project_id, claim_ids=(claim_b.id,))

    report = await build_report(store, project_id, generated_at=FIXED_NOW)

    assert isinstance(report, AnalysisReport)
    assert report.total_papers == 2
    assert report.reviews_total == 3
    assert report.papers_with_reviews == 2
    assert report.generated_at == FIXED_NOW


async def test_by_year_counts_each_paper_once_at_its_first_submission(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    _, version, _ = await add_paper(store, project_id, forum="paper-a", year=2021)
    await store.submissions.create(
        Submission(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            version_id=version.id,
            venue="NeurIPS",
            year=2019,
            forum="paper-a",
            original_decision="Reject",
            normalized_decision=DecisionCategory.PEER_REVIEWED_REJECTION,
            label_source=DecisionLabelSource.DATASET_REPORTED,
        )
    )
    await add_paper(store, project_id, forum="paper-b", year=2020)
    await add_paper(store, project_id, forum="paper-c", year=2020)

    report = await build_report(store, project_id, generated_at=FIXED_NOW)

    assert report.by_year == {2019: 1, 2020: 2}
    assert sum(report.by_year.values()) == report.total_papers


async def test_by_objection_counts_only_unresolved_codes_sorted_by_count_then_code(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    await add_criticism(
        store,
        project_id,
        taxonomy=(ObjectionCode.STAT, ObjectionCode.BASE),
        status=ObjectionState.UNRESOLVED,
    )
    await add_criticism(
        store,
        project_id,
        taxonomy=(ObjectionCode.STAT,),
        status=ObjectionState.DISPUTED,
        source_note="review-2#issue-1",
    )
    await add_criticism(
        store,
        project_id,
        taxonomy=(ObjectionCode.STAT, ObjectionCode.STAT),
        status=ObjectionState.PARTLY_ADDRESSED,
        source_note="review-3#issue-1",
    )
    await add_criticism(
        store,
        project_id,
        taxonomy=(ObjectionCode.NOV,),
        status=ObjectionState.ADDRESSED,
        source_note="review-4#issue-1",
    )
    await add_criticism(
        store,
        project_id,
        taxonomy=(ObjectionCode.GEN,),
        status=ObjectionState.UNASSESSABLE,
        source_note="review-5#issue-1",
    )
    await add_criticism(
        store,
        project_id,
        taxonomy=(ObjectionCode.ABL,),
        status=ObjectionState.CHECKED,
        source_note="review-6#issue-1",
    )

    report = await build_report(store, project_id, generated_at=FIXED_NOW)

    assert report.by_objection == (
        ObjectionCount(code=ObjectionCode.STAT, count=3),
        ObjectionCount(code=ObjectionCode.ABL, count=1),
        ObjectionCount(code=ObjectionCode.BASE, count=1),
    )


async def test_ranking_sums_unresolved_weights_and_breaks_ties_by_forum(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    _, version_z, _ = await add_paper(
        store, project_id, forum="zzz", year=2020, title="Zeta paper"
    )
    _, version_a, _ = await add_paper(
        store, project_id, forum="aaa", year=2021, title="Alpha paper"
    )
    claim_z = await add_claim(store, project_id, version_z)
    claim_a = await add_claim(store, project_id, version_a)
    # z: 3.0 + 2.0 = 5.0 unresolved; addressed, unassessable and adjudicated
    # criticisms never contribute.
    await add_criticism(store, project_id, claim_ids=(claim_z.id,), severity=4, agreement=3, confidence=2)
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_z.id,),
        severity=2,
        agreement=1,
        confidence=3,
        source_note="review-2#issue-1",
    )
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_z.id,),
        severity=4,
        agreement=4,
        confidence=4,
        status=ObjectionState.ADDRESSED,
        source_note="review-3#issue-1",
    )
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_z.id,),
        severity=4,
        agreement=4,
        confidence=4,
        status=ObjectionState.UNASSESSABLE,
        source_note="review-4#issue-1",
    )
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_z.id,),
        severity=4,
        agreement=4,
        confidence=4,
        status=ObjectionState.ADJUDICATED,
        source_note="review-5#issue-1",
    )
    # a: 4.0 + 1.0 = 5.0, tying z; the lower forum wins.
    await add_criticism(store, project_id, claim_ids=(claim_a.id,), severity=4, agreement=4, confidence=4)
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_a.id,),
        severity=1,
        agreement=1,
        confidence=1,
        source_note="review-2#issue-1",
    )

    report = await build_report(store, project_id, generated_at=FIXED_NOW)

    assert [paper.rank for paper in report.top] == [1, 2]
    assert [paper.forum for paper in report.top] == ["aaa", "zzz"]
    assert [paper.title for paper in report.top] == ["Alpha paper", "Zeta paper"]
    assert report.top[0].weight == pytest.approx(5.0)
    assert report.top[1].weight == pytest.approx(5.0)
    assert report.top[1].unresolved == 2
    assert report.top[0].year == 2021


async def test_top_n_limits_the_ranking_and_keeps_sequential_ranks(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    for index, forum in enumerate(("paper-a", "paper-b", "paper-c")):
        _, version, _ = await add_paper(store, project_id, forum=forum, year=2020 + index)
        claim = await add_claim(store, project_id, version)
        await add_criticism(
            store, project_id, claim_ids=(claim.id,), severity=3, agreement=3, confidence=3
        )

    report = await build_report(store, project_id, top_n=2, generated_at=FIXED_NOW)

    assert [paper.rank for paper in report.top] == [1, 2]
    assert [paper.forum for paper in report.top] == ["paper-a", "paper-b"]
    assert report.total_papers == 3


async def test_ranking_includes_papers_without_objections_at_zero_weight(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    _, version, _ = await add_paper(store, project_id, forum="paper-a", year=2020)
    await add_paper(store, project_id, forum="paper-b", year=2021)
    claim = await add_claim(store, project_id, version)
    await add_criticism(store, project_id, claim_ids=(claim.id,), severity=2, agreement=2, confidence=2)

    report = await build_report(store, project_id, generated_at=FIXED_NOW)

    assert [paper.forum for paper in report.top] == ["paper-a", "paper-b"]
    assert report.top[1].weight == 0.0
    assert report.top[1].unresolved == 0


async def test_criticism_is_attributed_through_evidence_spans(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    _, version, _ = await add_paper(store, project_id, forum="paper-a", year=2020)
    span = await store.evidence_spans.create(
        EvidenceSpan(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            version_id=version.id,
            locator="review-1/weaknesses",
            artifact_digest="a" * 64,
            text_digest="b" * 64,
            extractor="unit-test",
        )
    )
    await add_criticism(
        store,
        project_id,
        claim_ids=(),
        evidence_ids=(span.id,),
        severity=4,
        agreement=4,
        confidence=4,
    )

    report = await build_report(store, project_id, generated_at=FIXED_NOW)

    assert report.top[0].forum == "paper-a"
    assert report.top[0].weight == pytest.approx(4.0)
    assert report.papers_with_reviews == 1


async def test_exclusions_pass_through_from_the_importer_report(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    await add_paper(store, project_id, forum="paper-a", year=2020)

    plain = await build_report(store, project_id, generated_at=FIXED_NOW)
    with_exclusions = await build_report(
        store,
        project_id,
        exclusions={"manifest_mismatch": 2, "hash_mismatch": 1},
        generated_at=FIXED_NOW,
    )

    assert plain.exclusions == {}
    assert with_exclusions.exclusions == {"hash_mismatch": 1, "manifest_mismatch": 2}


async def test_titles_override_supplies_display_titles(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    await add_paper(store, project_id, forum="paper-a", year=2020)

    report = await build_report(
        store,
        project_id,
        titles={"paper-a": "The Real Title"},
        generated_at=FIXED_NOW,
    )

    assert report.top[0].title == "The Real Title"


async def test_report_is_deterministic_for_the_same_corpus(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    _, version, _ = await add_paper(store, project_id, forum="paper-a", year=2020)
    claim = await add_claim(store, project_id, version)
    await add_criticism(store, project_id, claim_ids=(claim.id,), taxonomy=(ObjectionCode.STAT,))

    first = await build_report(store, project_id, generated_at=FIXED_NOW)
    second = await build_report(store, project_id, generated_at=FIXED_NOW)

    assert first.model_dump() == second.model_dump()


async def test_by_year_objection_counts_unresolved_codes_per_submission_year(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    _, version_2020, _ = await add_paper(store, project_id, forum="paper-2020", year=2020)
    _, version_2021, _ = await add_paper(store, project_id, forum="paper-2021", year=2021)
    await add_paper(store, project_id, forum="paper-2022", year=2022)
    claim_2020 = await add_claim(store, project_id, version_2020)
    claim_2021 = await add_claim(store, project_id, version_2021)
    # A code repeated inside one criticism counts once.
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_2020.id,),
        taxonomy=(ObjectionCode.STAT, ObjectionCode.STAT),
    )
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_2020.id,),
        taxonomy=(ObjectionCode.STAT, ObjectionCode.BASE),
        source_note="review-2#issue-1",
    )
    # Addressed criticisms never appear in the per-year objection counts.
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_2020.id,),
        taxonomy=(ObjectionCode.NOV,),
        status=ObjectionState.ADDRESSED,
        source_note="review-3#issue-1",
    )
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_2021.id,),
        taxonomy=(ObjectionCode.BASE, ObjectionCode.ABL),
        source_note="review-4#issue-1",
    )

    report = await build_report(store, project_id, generated_at=FIXED_NOW)

    assert report.by_year_objection == {
        # STAT 2 outranks BASE 1; STAT appears only in 2020.
        2020: (
            ObjectionCount(code=ObjectionCode.STAT, count=2),
            ObjectionCount(code=ObjectionCode.BASE, count=1),
        ),
        # Ties break by code: ABL before BASE; ABL appears only in 2021.
        2021: (
            ObjectionCount(code=ObjectionCode.ABL, count=1),
            ObjectionCount(code=ObjectionCode.BASE, count=1),
        ),
    }
    # The year with no objections is absent, not an empty tuple.
    assert 2022 not in report.by_year_objection
    assert set(report.by_year_objection) <= set(report.by_year)


async def test_mean_severity_by_year_averages_reviewer_criticisms(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    _, version_2020, _ = await add_paper(store, project_id, forum="paper-2020", year=2020)
    _, version_2021, _ = await add_paper(store, project_id, forum="paper-2021", year=2021)
    await add_paper(store, project_id, forum="paper-2022", year=2022)
    claim_2020 = await add_claim(store, project_id, version_2020)
    claim_2021 = await add_claim(store, project_id, version_2021)
    await add_criticism(store, project_id, claim_ids=(claim_2020.id,), severity=2)
    await add_criticism(
        store, project_id, claim_ids=(claim_2020.id,), severity=3, source_note="review-2#issue-1"
    )
    await add_criticism(
        store, project_id, claim_ids=(claim_2020.id,), severity=3, source_note="review-3#issue-1"
    )
    # Non-reviewer speakers are not reviewer criticisms.
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_2020.id,),
        severity=4,
        speaker="meta_review",
        source_note="meta#issue-1",
    )
    # Severity trends cover every reviewer criticism, addressed or not.
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_2021.id,),
        severity=4,
        status=ObjectionState.ADDRESSED,
        source_note="review-4#issue-1",
    )

    report = await build_report(store, project_id, generated_at=FIXED_NOW)

    assert report.mean_severity_by_year == {2020: 2.67, 2021: 4.0}
    assert 2022 not in report.mean_severity_by_year


async def test_per_year_trends_are_deterministic_and_ordered_by_year_in_json(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    # Insert 2021 before 2020 so ordering cannot come from paper insertion order.
    _, version_2021, _ = await add_paper(store, project_id, forum="paper-2021", year=2021)
    _, version_2020, _ = await add_paper(store, project_id, forum="paper-2020", year=2020)
    claim_2021 = await add_claim(store, project_id, version_2021)
    claim_2020 = await add_claim(store, project_id, version_2020)
    await add_criticism(
        store, project_id, claim_ids=(claim_2021.id,), taxonomy=(ObjectionCode.STAT,), severity=3
    )
    await add_criticism(
        store,
        project_id,
        claim_ids=(claim_2020.id,),
        taxonomy=(ObjectionCode.BASE,),
        severity=1,
        source_note="review-2#issue-1",
    )

    first = await build_report(store, project_id, generated_at=FIXED_NOW)
    second = await build_report(store, project_id, generated_at=FIXED_NOW)

    assert first.model_dump() == second.model_dump()
    assert list(first.by_year_objection) == [2020, 2021]
    assert list(first.mean_severity_by_year) == [2020, 2021]
    exported = json.loads(first.model_dump_json())
    assert list(exported["by_year_objection"]) == ["2020", "2021"]
    assert list(exported["mean_severity_by_year"]) == ["2020", "2021"]
