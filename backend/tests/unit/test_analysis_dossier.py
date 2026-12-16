from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from pathlib import Path

from app.analysis.base import AnalysisReport
from app.analysis.dossier import export_report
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

REVIEW_TEXT = (
    "Summary: the paper studies memory in agents.\n\n"
    "Weakness: the baseline is missing a tuned comparator.\n\n"
    "Weakness: no error bars on Table 2."
)
QUOTED = "Weakness: no error bars on Table 2."


async def _seed_paper(
    store: InMemoryStore,
    project_id: uuid.UUID,
    *,
    forum: str = "paper-01",
    year: int = 2024,
    title: str = "A Paper About Memory",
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
            venue="ICLR",
            year=year,
            forum=forum,
            original_decision="Reject",
            normalized_decision=DecisionCategory.PEER_REVIEWED_REJECTION,
            label_source=DecisionLabelSource.DATASET_REPORTED,
        )
    )
    return work, version, submission


async def _seed_claim(store: InMemoryStore, project_id: uuid.UUID, version: Version) -> Claim:
    return await store.claims.create(
        Claim(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            version_id=version.id,
            claim_type=ClaimType.OBSERVATION,
            text="Agent memory improves long-horizon accuracy.",
        )
    )


async def _seed_span(
    store: InMemoryStore,
    project_id: uuid.UUID,
    version: Version,
    *,
    text: str,
    digest_text: str | None = None,
    locator: str = "review-1/weaknesses",
) -> EvidenceSpan:
    ref = await store.artifacts.put(REVIEW_TEXT.encode(), "text/plain")
    start = REVIEW_TEXT.index(text)
    return await store.evidence_spans.create(
        EvidenceSpan(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            version_id=version.id,
            locator=locator,
            artifact_digest=ref.digest,
            start_offset=start,
            end_offset=start + len(text),
            text_digest=hashlib.sha256((digest_text or text).encode()).hexdigest(),
            extractor="unit-test",
        )
    )


async def _seed_criticism(
    store: InMemoryStore,
    project_id: uuid.UUID,
    *,
    claim_ids: tuple[uuid.UUID, ...],
    evidence_ids: tuple[uuid.UUID, ...] = (),
    taxonomy: tuple[ObjectionCode, ...] = (),
    severity: int = 2,
    agreement: int = 2,
    confidence: int = 2,
    status: ObjectionState = ObjectionState.UNRESOLVED,
    source_note: str = "review-1#issue-1",
) -> Criticism:
    return await store.criticisms.create(
        Criticism(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            source_note=source_note,
            speaker_type="reviewer",
            claim_ids=claim_ids,
            taxonomy=taxonomy,
            severity=severity,
            agreement=agreement,
            confidence=confidence,
            current_status=status,
            evidence_ids=evidence_ids,
        )
    )


async def _seed_corpus(store: InMemoryStore, project_id: uuid.UUID) -> None:
    _, version, _ = await _seed_paper(store, project_id)
    claim = await _seed_claim(store, project_id, version)
    span = await _seed_span(store, project_id, version, text=QUOTED)
    await _seed_criticism(
        store,
        project_id,
        claim_ids=(claim.id,),
        evidence_ids=(span.id,),
        taxonomy=(ObjectionCode.STAT, ObjectionCode.DATA),
        severity=3,
        agreement=2,
        confidence=4,
    )
    await _seed_criticism(
        store,
        project_id,
        claim_ids=(claim.id,),
        taxonomy=(ObjectionCode.COMM,),
        status=ObjectionState.ADDRESSED,
        source_note="review-1#issue-2",
    )


async def test_export_writes_report_index_and_one_dossier_per_top_paper(
    memory_store: InMemoryStore, project_id: uuid.UUID, tmp_path: Path
) -> None:
    store = memory_store
    await _seed_corpus(store, project_id)

    report = await build_report(store, project_id, generated_at=FIXED_NOW)
    paths = export_report(report, tmp_path)

    assert sorted(path.name for path in paths) == [
        "dossier-1-paper-01.md",
        "index.md",
        "report.json",
    ]
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "dossier-1-paper-01.md",
        "index.md",
        "report.json",
    ]

    dossier = (tmp_path / "dossier-1-paper-01.md").read_text()
    assert "# 1. A Paper About Memory" in dossier
    assert "forum: paper-01" in dossier
    assert "year: 2024" in dossier
    assert "venue: ICLR" in dossier
    assert "weight: 3.00" in dossier
    assert "unresolved objections: 1" in dossier
    assert "STAT, DATA" in dossier
    assert "status: unresolved" in dossier
    assert "severity: 3, agreement: 2, confidence: 4" in dossier
    assert f'> {QUOTED}' in dossier
    assert "COMM" not in dossier


async def test_dossier_excerpt_is_verbatim_from_the_retained_review_text(
    memory_store: InMemoryStore, project_id: uuid.UUID, tmp_path: Path
) -> None:
    store = memory_store
    await _seed_corpus(store, project_id)

    report = await build_report(store, project_id, generated_at=FIXED_NOW)
    export_report(report, tmp_path)

    dossier = (tmp_path / "dossier-1-paper-01.md").read_text()
    assert QUOTED in REVIEW_TEXT
    assert f"> {QUOTED}" in dossier


async def test_mismatched_span_digest_never_produces_a_quote(
    memory_store: InMemoryStore, project_id: uuid.UUID, tmp_path: Path
) -> None:
    store = memory_store
    _, version, _ = await _seed_paper(store, project_id)
    claim = await _seed_claim(store, project_id, version)
    span = await _seed_span(store, project_id, version, text=QUOTED, digest_text="something else")
    await _seed_criticism(store, project_id, claim_ids=(claim.id,), evidence_ids=(span.id,))

    report = await build_report(store, project_id, generated_at=FIXED_NOW)
    export_report(report, tmp_path)

    dossier = (tmp_path / "dossier-1-paper-01.md").read_text()
    assert QUOTED not in dossier
    assert "excerpt: unavailable" in dossier


async def test_index_lists_the_ranking_in_order(
    memory_store: InMemoryStore, project_id: uuid.UUID, tmp_path: Path
) -> None:
    store = memory_store
    _, version_a, _ = await _seed_paper(store, project_id, forum="paper-b", title="Second")
    claim_a = await _seed_claim(store, project_id, version_a)
    await _seed_criticism(store, project_id, claim_ids=(claim_a.id,))
    _, version_b, _ = await _seed_paper(store, project_id, forum="paper-a", title="First")
    claim_b = await _seed_claim(store, project_id, version_b)
    await _seed_criticism(
        store,
        project_id,
        claim_ids=(claim_b.id,),
        severity=4,
        agreement=4,
        confidence=4,
        source_note="review-2#issue-1",
    )

    report = await build_report(store, project_id, generated_at=FIXED_NOW)
    export_report(report, tmp_path)

    index = (tmp_path / "index.md").read_text()
    assert index.index("paper-a") < index.index("paper-b")
    assert "dossier-1-paper-a.md" in index
    assert "dossier-2-paper-b.md" in index


async def test_export_is_byte_identical_for_the_same_report(
    memory_store: InMemoryStore, project_id: uuid.UUID, tmp_path: Path
) -> None:
    store = memory_store
    await _seed_corpus(store, project_id)
    report = await build_report(store, project_id, generated_at=FIXED_NOW)

    first = tmp_path / "first"
    second = tmp_path / "second"
    export_report(report, first)
    export_report(report, second)

    names = sorted(path.name for path in first.iterdir())
    assert names == sorted(path.name for path in second.iterdir())
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name


async def test_report_json_round_trips_the_frozen_contract(
    memory_store: InMemoryStore, project_id: uuid.UUID, tmp_path: Path
) -> None:
    store = memory_store
    await _seed_corpus(store, project_id)
    report = await build_report(store, project_id, generated_at=FIXED_NOW)

    export_report(report, tmp_path)

    parsed = AnalysisReport.model_validate_json((tmp_path / "report.json").read_text())
    assert parsed.model_dump() == report.model_dump()
    assert parsed.by_year == {2024: 1}
