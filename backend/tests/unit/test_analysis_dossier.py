from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from pathlib import Path

from app.analysis.base import AnalysisReport
from app.analysis.dossier import (
    ObjectionDetail,
    PaperDossier,
    abstract_excerpt,
    enrich_dossiers,
    export_report,
    render_dossier,
)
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
    aliases: tuple[str, ...] = (),
    decision: str = "Reject",
) -> tuple[Work, Version, Submission]:
    work = await store.works.create(
        Work(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            canonical_id=forum,
            topic=title,
            aliases=aliases,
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
            original_decision=decision,
            normalized_decision=DecisionCategory.PEER_REVIEWED_REJECTION,
            label_source=DecisionLabelSource.DATASET_REPORTED,
        )
    )
    return work, version, submission


async def _seed_claim(
    store: InMemoryStore,
    project_id: uuid.UUID,
    version: Version,
    *,
    text: str = "Agent memory improves long-horizon accuracy.",
) -> Claim:
    return await store.claims.create(
        Claim(
            project_id=project_id,
            actor=ACTOR,
            provenance=PROVENANCE,
            version_id=version.id,
            claim_type=ClaimType.OBSERVATION,
            text=text,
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
    document: str = REVIEW_TEXT,
) -> EvidenceSpan:
    ref = await store.artifacts.put(document.encode(), "text/plain")
    start = document.index(text)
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
    speaker: str = "reviewer",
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


FORUM = "2L1OxhQCwS"
ABSTRACT = (
    "Agent memory improves long-horizon accuracy by 3.1 points.\n"
    "The gain survives a length-matched control."
)
META_REVIEW = "The baseline is untuned and the error bars are missing."
META_DOCUMENT = f"## meta-review\n\n{META_REVIEW}\n"
DEFAULT_WORK_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")


def _claim(text: str) -> Claim:
    return Claim(
        project_id=uuid.UUID(int=0),
        actor=ACTOR,
        provenance=PROVENANCE,
        version_id=uuid.UUID(int=1),
        claim_type=ClaimType.OBSERVATION,
        text=text,
    )


def _objection(
    source_note: str,
    *,
    weight: float = 2.0,
    severity: int = 2,
    codes: tuple[str, ...] = ("BASE",),
    excerpt: str | None = None,
) -> ObjectionDetail:
    return ObjectionDetail(
        criticism_id=uuid.uuid5(uuid.NAMESPACE_URL, source_note),
        codes=codes,
        status="unresolved",
        severity=severity,
        agreement=2,
        confidence=2,
        weight=weight,
        source_note=source_note,
        excerpt=excerpt,
    )


def _paper(
    objections: tuple[ObjectionDetail, ...] = (),
    *,
    work_id: uuid.UUID = DEFAULT_WORK_ID,
    abstract: str | None = None,
    decision: str | None = None,
    meta_review: str | None = None,
    arxiv_id: str | None = None,
    code_url: str | None = None,
) -> PaperDossier:
    return PaperDossier(
        rank=1,
        work_id=work_id,
        forum=FORUM,
        title="A Paper About Memory",
        year=2025,
        venue="ICLR",
        weight=sum(objection.weight for objection in objections),
        unresolved=len(objections),
        objections=objections,
        abstract=abstract,
        decision=decision,
        meta_review=meta_review,
        arxiv_id=arxiv_id,
        code_url=code_url,
    )


def test_dossier_renders_abstract_decision_meta_review_and_links() -> None:
    dossier = _paper(
        (_objection("review-1#issue-1"),),
        abstract=ABSTRACT,
        decision="Reject (poster)",
        meta_review=META_REVIEW,
        arxiv_id="2501.01234",
        code_url="https://github.com/example/agent-memory",
    )

    text = render_dossier(dossier)

    assert f"- openreview: https://openreview.net/forum?id={FORUM}" in text
    assert "- official decision: Reject (poster)" in text
    assert "- arXiv: 2501.01234" in text
    assert "- code: https://github.com/example/agent-memory" in text
    assert "## Abstract" in text
    for line in ABSTRACT.splitlines():
        assert f"> {line}" in text
    assert "## Meta-review" in text
    assert f"> {META_REVIEW}" in text


def test_dossier_omits_sections_without_data() -> None:
    text = render_dossier(_paper())

    assert "## Abstract" not in text
    assert "## Meta-review" not in text
    assert "official decision" not in text
    assert "arXiv" not in text
    assert "- code:" not in text
    assert "reviewer ratings" not in text
    assert "N/A" not in text
    assert "unavailable" not in text


def test_dossier_shows_the_three_strongest_objections_in_order() -> None:
    objections = (
        _objection("o-1", weight=1.0),
        _objection("o-2", weight=4.0),
        _objection("o-3", weight=2.33),
        _objection("o-4", weight=3.0),
        _objection("o-5", weight=3.67),
    )

    text = render_dossier(_paper(objections))

    positions = [text.index(f"source note: {note}") for note in ("o-2", "o-5", "o-4")]
    assert positions == sorted(positions)
    assert "source note: o-1" not in text
    assert "source note: o-3" not in text
    assert "3 strongest of 5" in text


def test_dossier_objection_order_does_not_depend_on_input_order() -> None:
    first = _objection("o-a", weight=3.0, codes=("STAT",))
    second = _objection("o-b", weight=3.0, codes=("BASE",))

    forward = render_dossier(_paper((first, second)))
    backward = render_dossier(_paper((second, first)))

    assert forward == backward
    assert forward.index("source note: o-b") < forward.index("source note: o-a")


def test_dossier_reports_severity_stats() -> None:
    objections = (
        _objection("o-1", severity=4),
        _objection("o-2", severity=1),
        _objection("o-3", severity=3),
    )

    text = render_dossier(_paper(objections))

    assert "- reviewer ratings: 3 (min 1, mean 2.67, max 4)" in text


def test_dossier_output_is_deterministic() -> None:
    dossier = _paper(
        (_objection("o-1", weight=2.0), _objection("o-2", weight=3.0)),
        abstract=ABSTRACT,
        decision="Reject",
        meta_review=META_REVIEW,
        code_url="https://github.com/example/agent-memory",
    )

    assert render_dossier(dossier) == render_dossier(dossier)


def test_abstract_excerpt_cuts_at_a_sentence_boundary() -> None:
    claims = [_claim("First sentence here."), _claim("Second sentence that is long.")]

    excerpt = abstract_excerpt(claims, limit=25)

    assert excerpt == "First sentence here."


async def test_enrichment_reads_abstract_decision_meta_review_and_aliases(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    work, version, _ = await _seed_paper(
        store,
        project_id,
        forum=FORUM,
        aliases=("2501.01234", "https://github.com/example/agent-memory"),
        decision="Reject (poster)",
    )
    await _seed_claim(store, project_id, version, text="Agent memory helps long-horizon tasks.")
    await _seed_claim(
        store, project_id, version, text="The gain survives a length-matched control."
    )
    span = await _seed_span(
        store,
        project_id,
        version,
        text=META_REVIEW,
        locator="meta-review",
        document=META_DOCUMENT,
    )
    await _seed_criticism(
        store,
        project_id,
        claim_ids=(),
        evidence_ids=(span.id,),
        speaker="meta_review",
        source_note=f"hf-seed:{FORUM}:meta-review",
    )

    enriched = await enrich_dossiers(store, project_id, (_paper(work_id=work.id),))

    text = render_dossier(enriched[0])
    assert "- official decision: Reject (poster)" in text
    assert "- arXiv: 2501.01234" in text
    assert "- code: https://github.com/example/agent-memory" in text
    assert "## Abstract" in text
    assert (
        "> Agent memory helps long-horizon tasks. The gain survives a length-matched control."
        in text
    )
    assert "## Meta-review" in text
    assert f"> {META_REVIEW}" in text


async def test_enrichment_omits_sections_when_store_data_is_absent(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    work, version, _ = await _seed_paper(store, project_id, forum=FORUM, decision="")
    span = await _seed_span(
        store,
        project_id,
        version,
        text=META_REVIEW,
        digest_text="not the retained text",
        locator="meta-review",
        document=META_DOCUMENT,
    )
    await _seed_criticism(
        store,
        project_id,
        claim_ids=(),
        evidence_ids=(span.id,),
        speaker="meta_review",
    )

    enriched = await enrich_dossiers(store, project_id, (_paper(work_id=work.id),))

    text = render_dossier(enriched[0])
    assert "## Abstract" not in text
    assert "## Meta-review" not in text
    assert "official decision" not in text
    assert "arXiv" not in text
    assert "- code:" not in text


async def test_enrichment_is_deterministic(
    memory_store: InMemoryStore, project_id: uuid.UUID
) -> None:
    store = memory_store
    work, version, _ = await _seed_paper(store, project_id, forum=FORUM, aliases=("2501.01234",))
    await _seed_claim(store, project_id, version)

    first = await enrich_dossiers(store, project_id, (_paper(work_id=work.id),))
    second = await enrich_dossiers(store, project_id, (_paper(work_id=work.id),))

    assert first == second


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
