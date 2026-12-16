"""Tasks H and J: real seed importer (spec sections 4.1 IN-01, 4.2, 5.1 and 5.2).

The three-row fixture in ``tests/fixtures/seed_real`` is cut from the real
``scratch/hf-seed`` files; ``source.json`` records the source dataset and the
sha256 of both files at cut time. Tests mutate copies of it to exercise every
exclusion reason, and import it into the in-memory store to assert the mapping,
span resolution and idempotency behaviour a consumer depends on.

Task J adds the quality invariants: every reviewer criticism links at least one
evidence span that resolves against the retained review text, the taxonomy is
assigned from weaknesses + questions + summary with the documented mapping, and
low-information reviews are flagged with zero weight signals.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.domain.seed import SeedReview
from app.domain.types import DecisionCategory, DecisionLabelSource, ObjectionCode, ObjectionState
from app.ingest.real_seed import (
    TAXONOMY_PATTERNS,
    ExclusionReason,
    ImportReport,
    RealSeedCorpus,
    RealSeedImporter,
    SpanResolutionError,
    agreement_from_confidence,
    confidence_from_confidence,
    is_low_information,
    resolve_span,
    severity_from_rating,
    taxonomy_for,
    taxonomy_for_review,
    taxonomy_text,
)
from app.shared.idempotency import canonical_request_digest
from tests.support.memory_store import InMemoryStore

FIXTURE_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "seed_real"
FORUMS = ("SyL9u-WA-", "r1esnoAqt7", "MWtm2f1tyG")
META_FORUM = "r1esnoAqt7"
MISSING_DECISION_FORUM = "r1esnoAqt7"


def _read_rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().split("\n") if line.strip()]


def _write_rows(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))


def _mutated_seed(
    tmp_path: Path,
    mutate: Callable[[list[dict[str, Any]], list[dict[str, Any]]], None],
) -> Path:
    seed_dir = tmp_path / "seed"
    shutil.copytree(FIXTURE_ROOT, seed_dir)
    dataset = _read_rows(seed_dir / "dataset.jsonl")
    manifest = _read_rows(seed_dir / "manifest.jsonl")
    mutate(dataset, manifest)
    _write_rows(seed_dir / "dataset.jsonl", dataset)
    _write_rows(seed_dir / "manifest.jsonl", manifest)
    return seed_dir


def _by_forum(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {row["forum"]: row for row in rows}


def _reasons(entries: list[Any]) -> dict[str, ExclusionReason]:
    return {entry.forum: entry.exclusion for entry in entries if entry.exclusion is not None}


def test_fixture_records_its_source_revision() -> None:
    source = json.loads((FIXTURE_ROOT / "source.json").read_text())
    assert source["dataset"] == "Vidushee/iclr-rejected-papers-with-code-1k"
    assert set(source["source_file_sha256"]) == {"manifest.jsonl", "dataset.jsonl"}
    assert tuple(source["forums"]) == FORUMS
    assert source["rows"] == 3


def test_corpus_reads_and_cross_checks_both_files() -> None:
    corpus = RealSeedCorpus(FIXTURE_ROOT)
    entries = corpus.load()

    assert [entry.forum for entry in entries] == list(FORUMS)
    assert all(entry.exclusion is None for entry in entries)
    assert {entry.row.year for entry in entries if entry.row} == {2018, 2019, 2026}
    meta_entry = next(entry for entry in entries if entry.forum == META_FORUM)
    assert meta_entry.row is not None and meta_entry.row.meta_review.strip()
    assert len(meta_entry.row.reviews) == 3
    assert all(len(entry.digest) == 64 for entry in entries)
    assert corpus.manifest_digest == hashlib.sha256((FIXTURE_ROOT / "manifest.jsonl").read_bytes()).hexdigest()


def test_manifest_title_mismatch_is_excluded_with_a_reason(tmp_path: Path) -> None:
    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        _by_forum(manifest)[FORUMS[0]]["title"] = "A different title"

    entries = RealSeedCorpus(_mutated_seed(tmp_path, mutate)).load()

    reasons = _reasons(entries)
    assert reasons == {FORUMS[0]: ExclusionReason.MANIFEST_MISMATCH}
    assert FORUMS[0] in next(e for e in entries if e.forum == FORUMS[0]).detail


def test_manifest_year_mismatch_is_excluded_with_a_reason(tmp_path: Path) -> None:
    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        _by_forum(manifest)[FORUMS[1]]["year"] = 1999

    entries = RealSeedCorpus(_mutated_seed(tmp_path, mutate)).load()

    assert _reasons(entries) == {FORUMS[1]: ExclusionReason.MANIFEST_MISMATCH}


def test_missing_manifest_row_is_excluded(tmp_path: Path) -> None:
    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        manifest.pop(0)

    entries = RealSeedCorpus(_mutated_seed(tmp_path, mutate)).load()

    assert _reasons(entries) == {FORUMS[0]: ExclusionReason.MANIFEST_MISSING}


def test_duplicate_dataset_forum_is_excluded(tmp_path: Path) -> None:
    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        dataset.append(dict(dataset[0]))

    entries = RealSeedCorpus(_mutated_seed(tmp_path, mutate)).load()

    assert len(entries) == 4
    assert list(_reasons(entries).values()) == [ExclusionReason.DUPLICATE_FORUM]


def test_empty_title_is_excluded(tmp_path: Path) -> None:
    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        _by_forum(dataset)[FORUMS[0]]["title"] = "  "
        _by_forum(manifest)[FORUMS[0]]["title"] = "  "

    entries = RealSeedCorpus(_mutated_seed(tmp_path, mutate)).load()

    assert _reasons(entries) == {FORUMS[0]: ExclusionReason.EMPTY_TITLE}


def test_unknown_year_is_excluded(tmp_path: Path) -> None:
    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        _by_forum(dataset)[FORUMS[0]]["year"] = 1999
        _by_forum(manifest)[FORUMS[0]]["year"] = 1999

    entries = RealSeedCorpus(_mutated_seed(tmp_path, mutate)).load()

    assert _reasons(entries) == {FORUMS[0]: ExclusionReason.UNKNOWN_YEAR}


def test_missing_review_is_excluded(tmp_path: Path) -> None:
    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        row = _by_forum(dataset)[FORUMS[0]]
        row["reviews"] = []
        row["num_reviews"] = 0

    entries = RealSeedCorpus(_mutated_seed(tmp_path, mutate)).load()

    assert _reasons(entries) == {FORUMS[0]: ExclusionReason.MISSING_REVIEW}


def test_review_count_mismatch_is_excluded(tmp_path: Path) -> None:
    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        row = _by_forum(dataset)[FORUMS[0]]
        row["reviews"] = row["reviews"][:1]

    entries = RealSeedCorpus(_mutated_seed(tmp_path, mutate)).load()

    assert _reasons(entries) == {FORUMS[0]: ExclusionReason.REVIEW_COUNT_MISMATCH}


def test_invalid_row_is_excluded_rather_than_crashing(tmp_path: Path) -> None:
    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        _by_forum(dataset)[FORUMS[0]]["num_reviews"] = "many"

    entries = RealSeedCorpus(_mutated_seed(tmp_path, mutate)).load()

    reasons = _reasons(entries)
    assert reasons[FORUMS[0]] is ExclusionReason.INVALID_ROW
    assert "num_reviews" in next(e for e in entries if e.forum == FORUMS[0]).detail


@pytest.mark.parametrize(
    ("relative_field", "digest_field", "content"),
    (
        ("paper_pdf", "paper_pdf_sha256", b"%PDF-1.4 fake paper"),
        ("code_archive", "code_archive_sha256", b"PK fake archive"),
    ),
)
def test_existing_artefact_is_verified_before_use(
    tmp_path: Path, relative_field: str, digest_field: str, content: bytes
) -> None:
    relative = "artefacts/sample.bin"

    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        row = _by_forum(dataset)[FORUMS[0]]
        row[relative_field] = relative
        row[digest_field] = hashlib.sha256(content).hexdigest()
        (tmp_path / "seed" / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / "seed" / relative).write_bytes(content)

    seed_dir = _mutated_seed(tmp_path, mutate)
    assert all(entry.exclusion is None for entry in RealSeedCorpus(seed_dir).load())

    (seed_dir / relative).write_bytes(content + b" tampered")
    entries = RealSeedCorpus(seed_dir).load()

    assert _reasons(entries) == {FORUMS[0]: ExclusionReason.HASH_MISMATCH}


def test_absent_artefact_files_are_metadata_only() -> None:
    entries = RealSeedCorpus(FIXTURE_ROOT).load()
    assert all(entry.exclusion is None for entry in entries)


def test_artefact_without_a_recorded_hash_is_not_used(tmp_path: Path) -> None:
    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        row = _by_forum(dataset)[FORUMS[0]]
        row["paper_pdf"] = "papers/sample.pdf"
        row["paper_pdf_sha256"] = None
        (tmp_path / "seed" / "papers").mkdir(parents=True, exist_ok=True)
        (tmp_path / "seed" / "papers" / "sample.pdf").write_bytes(b"%PDF unverifiable")

    entries = RealSeedCorpus(_mutated_seed(tmp_path, mutate)).load()

    assert all(entry.exclusion is None for entry in entries)


async def _import(seed_dir: Path = FIXTURE_ROOT) -> tuple[InMemoryStore, uuid.UUID, ImportReport]:
    store = InMemoryStore.create()
    project_id = uuid.uuid4()
    report = await RealSeedImporter(store, project_id=project_id).import_corpus(
        RealSeedCorpus(seed_dir)
    )
    return store, project_id, report


async def test_import_maps_rows_to_the_contract_records() -> None:
    store, project_id, report = await _import()

    assert report.rows_read == 3
    assert report.imported == 3
    assert report.replayed == 0
    assert report.excluded == 0

    works, _ = await store.works.list(project_id)
    assert {work.canonical_id for work in works} == set(FORUMS)

    versions, _ = await store.versions.list(project_id)
    assert {version.external_id for version in versions} == set(FORUMS)
    assert all(version.source == "hf_seed_real" for version in versions)
    assert all(version.source_revision == "seed" for version in versions)

    submissions, _ = await store.submissions.list(project_id)
    assert {submission.forum for submission in submissions} == set(FORUMS)
    assert all(submission.venue == "ICLR" for submission in submissions)
    assert all(submission.label_source is DecisionLabelSource.DATASET_REPORTED for submission in submissions)
    assert all(
        submission.normalized_decision is DecisionCategory.PEER_REVIEWED_REJECTION
        for submission in submissions
    )
    by_forum = {submission.forum: submission for submission in submissions}
    assert by_forum[MISSING_DECISION_FORUM].original_decision == ""
    assert by_forum[MISSING_DECISION_FORUM].decision_available is False
    assert by_forum["SyL9u-WA-"].original_decision == "Reject"
    assert by_forum["SyL9u-WA-"].decision_available is True


async def test_version_digest_is_the_canonical_row_digest() -> None:
    store, project_id, _ = await _import()
    raw_rows = _by_forum(_read_rows(FIXTURE_ROOT / "dataset.jsonl"))

    versions, _ = await store.versions.list(project_id)
    for version in versions:
        assert version.digest == canonical_request_digest(raw_rows[version.external_id])


async def test_review_spans_resolve_against_the_retained_document() -> None:
    store, project_id, report = await _import()

    spans, _ = await store.evidence_spans.list(project_id, limit=10_000)
    assert report.evidence_spans == len(spans)
    assert len(spans) > 3 * 3

    for span in spans:
        retained = store.artifacts.blobs[span.artifact_digest].decode("utf-8")
        text = resolve_span(retained, span)
        assert text
    locators = {span.locator for span in spans}
    assert any(locator.startswith("review/") and locator.endswith("/weaknesses") for locator in locators)


async def test_criticisms_cover_reviews_and_meta_reviews_without_resolving_anything() -> None:
    store, project_id, report = await _import()

    criticisms, _ = await store.criticisms.list(project_id, limit=10_000)
    assert report.criticisms == len(criticisms)
    assert all(criticism.current_status is not ObjectionState.ADDRESSED for criticism in criticisms)
    assert all(criticism.taxonomy for criticism in criticisms)
    assert all(0 <= value <= 4 for criticism in criticisms for value in (criticism.severity, criticism.agreement, criticism.confidence))

    meta = [criticism for criticism in criticisms if criticism.speaker_type == "meta_review"]
    assert len(meta) == 1
    assert meta[0].source_note.startswith(f"hf-seed:{META_FORUM}")
    assert meta[0].taxonomy

    reviewer = [criticism for criticism in criticisms if criticism.speaker_type == "reviewer"]
    assert len(reviewer) == 3 * 3


async def test_every_criticism_links_a_resolvable_span_and_every_paper_is_attributed() -> None:
    store, project_id, _ = await _import()

    criticisms, _ = await store.criticisms.list(project_id, limit=10_000)
    spans, _ = await store.evidence_spans.list(project_id, limit=10_000)
    spans_by_id = {span.id: span for span in spans}
    for criticism in criticisms:
        assert criticism.evidence_ids, criticism.source_note
        for span_id in criticism.evidence_ids:
            span = spans_by_id[span_id]
            retained = store.artifacts.blobs[span.artifact_digest].decode("utf-8")
            assert resolve_span(retained, span)

    works, _ = await store.works.list(project_id)
    versions, _ = await store.versions.list(project_id)
    work_of_version = {version.id: version.work_id for version in versions}
    attributed_works = {
        work_of_version[spans_by_id[span_id].version_id]
        for criticism in criticisms
        if criticism.speaker_type == "reviewer"
        for span_id in criticism.evidence_ids
    }
    assert attributed_works == {work.id for work in works}


@pytest.mark.parametrize("questions", ["Please refer to the weaknesses.", ""])
async def test_low_information_review_is_flagged_and_weighs_nothing(
    tmp_path: Path, questions: str
) -> None:
    review_id = "E23S76vTdl"

    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        row = _by_forum(dataset)[FORUMS[2]]
        review = next(item for item in row["reviews"] if item["id"] == review_id)
        for field in ("summary", "strengths", "weaknesses", "review_text"):
            review[field] = ""
        review["questions"] = questions
        review["rating"] = "10: strong accept"
        review["confidence"] = "5: absolutely certain"

    store = InMemoryStore.create()
    project_id = uuid.uuid4()
    await RealSeedImporter(store, project_id=project_id).import_corpus(
        RealSeedCorpus(_mutated_seed(tmp_path, mutate))
    )

    criticisms, _ = await store.criticisms.list(project_id, limit=10_000)
    flagged = next(c for c in criticisms if c.source_note.endswith(f"review:{review_id}"))
    assert flagged.taxonomy == (ObjectionCode.OTHER,)
    assert (flagged.severity, flagged.agreement, flagged.confidence) == (0, 0, 0)
    assert flagged.evidence_ids

    spans_by_id = {
        span.id: span for span in (await store.evidence_spans.list(project_id, limit=10_000))[0]
    }
    for span_id in flagged.evidence_ids:
        span = spans_by_id[span_id]
        retained = store.artifacts.blobs[span.artifact_digest].decode("utf-8")
        resolve_span(retained, span)

    informative = next(
        c
        for c in criticisms
        if c.speaker_type == "reviewer" and c.source_note != flagged.source_note
        and (c.agreement or c.confidence)
    )
    assert informative.agreement == informative.confidence


async def test_abstract_is_retained_and_claims_resolve_without_a_model() -> None:
    store, project_id, report = await _import()

    claims, _ = await store.claims.list(project_id, limit=10_000)
    assert report.claims == len(claims)
    assert claims

    raw_rows = _by_forum(_read_rows(FIXTURE_ROOT / "dataset.jsonl"))
    versions, _ = await store.versions.list(project_id)
    version_forum = {version.id: version.external_id for version in versions}
    for claim in claims:
        assert claim.text
        assert claim.evidence_ids
        span = await store.evidence_spans.get(project_id, claim.evidence_ids[0])
        assert span is not None
        retained = store.artifacts.blobs[span.artifact_digest].decode("utf-8")
        assert retained == raw_rows[version_forum[claim.version_id]]["abstract"]
        resolve_span(retained, span)


async def test_second_import_replays_and_creates_no_duplicates() -> None:
    store = InMemoryStore.create()
    project_id = uuid.uuid4()
    importer = RealSeedImporter(store, project_id=project_id)

    first = await importer.import_corpus(RealSeedCorpus(FIXTURE_ROOT))
    second = await importer.import_corpus(RealSeedCorpus(FIXTURE_ROOT))

    assert first.imported == 3 and first.replayed == 0
    assert second.imported == 0 and second.replayed == 3
    for repository in (
        store.works,
        store.versions,
        store.submissions,
        store.evidence_spans,
        store.claims,
        store.criticisms,
    ):
        records, _ = await repository.list(project_id, limit=10_000)
        assert len(records) == len({record.id for record in records})


async def test_exclusions_report_is_json_with_every_reason(tmp_path: Path) -> None:
    def mutate(dataset: list[dict[str, Any]], manifest: list[dict[str, Any]]) -> None:
        _by_forum(manifest)[FORUMS[0]]["title"] = "A different title"
        row = _by_forum(dataset)[FORUMS[1]]
        row["reviews"] = []
        row["num_reviews"] = 0

    store = InMemoryStore.create()
    project_id = uuid.uuid4()
    report = await RealSeedImporter(store, project_id=project_id).import_corpus(
        RealSeedCorpus(_mutated_seed(tmp_path, mutate))
    )

    payload = json.loads(json.dumps(report.to_json()))
    assert payload["rows_read"] == 3
    assert payload["imported"] == 1
    assert payload["excluded"] == 2
    assert payload["exclusions"]["manifest_mismatch"] == 1
    assert payload["exclusions"]["missing_review"] == 1
    assert set(payload["exclusions"]) == {reason.value for reason in ExclusionReason}
    assert {row["reason"] for row in payload["excluded_rows"]} == {
        "manifest_mismatch",
        "missing_review",
    }


def test_rating_maps_to_severity_and_confidence_maps_to_agreement_and_confidence() -> None:
    assert severity_from_rating(None) == 0
    assert severity_from_rating("") == 0
    assert severity_from_rating("1: strong reject") == 4
    assert severity_from_rating("3: reject, not good enough") == 3
    assert severity_from_rating("5: marginally below the acceptance threshold") == 2
    assert severity_from_rating("8: accept, good paper") == 1
    assert severity_from_rating("10: strong accept") == 0

    assert confidence_from_confidence(None) == 0
    assert confidence_from_confidence("1: educated guess") == 0
    assert confidence_from_confidence("3: fairly confident") == 2
    assert confidence_from_confidence("5: absolutely certain") == 4

    assert agreement_from_confidence(None) == 0
    assert agreement_from_confidence("1: educated guess") == 0
    assert agreement_from_confidence("3: fairly confident") == 2
    assert agreement_from_confidence("5: absolutely certain") == 4


def test_taxonomy_mapping_is_documented_for_every_code() -> None:
    import app.ingest.real_seed as module

    doc = module.__doc__ or ""
    for code in ObjectionCode:
        assert f"| {code.value} |" in doc
    assert set(TAXONOMY_PATTERNS) == set(ObjectionCode) - {ObjectionCode.OTHER}
    assert all(TAXONOMY_PATTERNS[code] for code in TAXONOMY_PATTERNS)
    assert "rating -> severity" in doc
    assert "confidence -> agreement and confidence" in doc
    assert "low-information" in doc


def test_taxonomy_text_joins_fields_in_order_and_falls_back_to_the_body() -> None:
    review = SeedReview(id="r1", weaknesses="weak", questions="question", summary="summary")
    assert taxonomy_text(review) == "weak\nquestion\nsummary"

    assert taxonomy_text(SeedReview(id="r2", review_text="the body")) == "the body"
    assert taxonomy_text(SeedReview(id="r3")) == ""


def test_taxonomy_reads_questions_and_summary_not_only_weaknesses() -> None:
    from_summary = taxonomy_for(taxonomy_text(SeedReview(id="r1", summary="No baseline comparison")))
    assert ObjectionCode.BASE in from_summary

    from_questions = taxonomy_for(
        taxonomy_text(SeedReview(id="r2", questions="No error bars or significance tests"))
    )
    assert ObjectionCode.STAT in from_questions


def test_presentation_complaints_do_not_map_to_theory() -> None:
    for text in (
        "There are many typos and the formatting is poor.",
        "The notation in Theorem 2 is confusing.",
        "The presentation of the proof section has typos.",
        "The paper is not well written and the assumptions are hard to follow.",
    ):
        assert ObjectionCode.THEORY not in taxonomy_for(text), text

    assert ObjectionCode.THEORY in taxonomy_for("The proof of Theorem 2 is wrong.")
    assert ObjectionCode.THEORY in taxonomy_for("The derivation assumes the data is Gaussian.")


def test_cost_maps_only_resource_remarks() -> None:
    assert ObjectionCode.COST not in taxonomy_for("This is done at the cost of accuracy.")
    assert ObjectionCode.COST not in taxonomy_for("The ICA cost function is differentiable.")
    assert ObjectionCode.COST in taxonomy_for("Inference latency and GPU memory are too high.")
    assert ObjectionCode.COST in taxonomy_for("The training cost is not reported.")
    assert ObjectionCode.COST in taxonomy_for("The method is too slow for deployment.")


def test_taxonomy_defaults_to_base_only_for_informative_text() -> None:
    assert taxonomy_for("") == (ObjectionCode.OTHER,)
    assert taxonomy_for("Please refer to the weaknesses.") == (ObjectionCode.OTHER,)
    assert taxonomy_for("The authors study an important problem.") == (ObjectionCode.BASE,)


def test_low_information_reviews_are_recognized() -> None:
    assert is_low_information("")
    assert is_low_information("Please refer to the weaknesses.")
    assert is_low_information("None")
    assert is_low_information("See above.")
    assert not is_low_information("The proof of Theorem 2 is missing.")


def test_pointer_review_is_flagged_even_with_a_descriptive_summary() -> None:
    review = SeedReview(
        id="r1",
        questions="Please refer to the weaknesses.",
        summary="The paper studies the effect of overparameterization.",
    )
    assert taxonomy_for_review(review) == (ObjectionCode.OTHER,)


def test_span_resolution_rejects_a_tampered_span() -> None:
    from app.domain.types import EvidenceSpan, Provenance

    text = "hello world"
    from app.extract.parser import text_digest

    span = EvidenceSpan(
        project_id=uuid.uuid4(),
        actor="test",
        provenance=Provenance(source="test"),
        version_id=uuid.uuid4(),
        locator="section-0/paragraph-0",
        artifact_digest=hashlib.sha256(text.encode()).hexdigest(),
        start_offset=0,
        end_offset=5,
        text_digest=text_digest("hello"),
        extractor="test",
    )
    assert resolve_span(text, span) == "hello"

    tampered = span.model_copy(update={"end_offset": 8})
    with pytest.raises(SpanResolutionError):
        resolve_span(text, tampered)
