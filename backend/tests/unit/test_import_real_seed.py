"""Task H: real seed importer (spec sections 4.1 IN-01, 4.2 and 5.2; ruling R20).

The three-row fixture in ``tests/fixtures/seed_real`` is cut from the real
``scratch/hf-seed`` files; ``source.json`` records the source dataset and the
sha256 of both files at cut time. Tests mutate copies of it to exercise every
exclusion reason, and import it into the in-memory store to assert the mapping,
span resolution and idempotency behaviour a consumer depends on.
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

from app.domain.types import DecisionCategory, DecisionLabelSource, ObjectionCode, ObjectionState
from app.ingest.real_seed import (
    ExclusionReason,
    ImportReport,
    RealSeedCorpus,
    RealSeedImporter,
    SpanResolutionError,
    agreement_from_ratings,
    confidence_from_confidence,
    resolve_span,
    severity_from_rating,
    taxonomy_for,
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


def test_rating_mapping_is_documented_and_missing_values_are_zero() -> None:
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

    assert agreement_from_ratings((), None) == 0
    assert agreement_from_ratings((5,), 5) == 4
    assert agreement_from_ratings((1, 5), 5) == 2
    assert agreement_from_ratings((1, 10), 1) == 0


def test_taxonomy_heuristic_reuses_the_extract_rules() -> None:
    assert "BASE" in {code.value for code in taxonomy_for("The baseline comparison is missing")}
    assert taxonomy_for("") == (ObjectionCode.OTHER,)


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
