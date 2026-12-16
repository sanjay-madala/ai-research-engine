"""Analysis report over an imported corpus (spec 5.2, 7.4, 13; ruling R21).

Read-only over the store: it pages the project's records, attributes every
criticism to the work(s) of the claims or evidence spans it targets, and ranks
papers by the summed weight of their unresolved objections. ``build_report``
returns the frozen ``AnalysisReport`` contract; the concrete value also
carries the per-objection dossier details (excluded from serialization) so the
exporter needs no second store pass.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from pydantic import Field

from app.analysis.base import (
    AnalysisReport,
    ObjectionCount,
    PaperRank,
    is_unresolved,
    objection_weight,
)
from app.analysis.dossier import ObjectionDetail, PaperDossier
from app.domain.types import (
    Claim,
    Criticism,
    EvidenceSpan,
    MutableRecord,
    ObjectionCode,
    Submission,
    Version,
    Work,
    utc_now,
)
from app.store.base import ArtifactRef, Repository, Store

PAGE_SIZE = 200


async def list_all[T: MutableRecord](
    repository: Repository[T], project_id: uuid.UUID
) -> list[T]:
    """Every record of one repository for a project, following cursor pages."""
    rows: list[T] = []
    cursor: str | None = None
    while True:
        page, cursor = await repository.list(project_id, cursor=cursor, limit=PAGE_SIZE)
        rows.extend(page)
        if cursor is None:
            return rows


def _submission_order(submission: Submission) -> tuple[int, str, str]:
    return (submission.year, submission.forum or "", str(submission.id))


class Corpus:
    """One project's records, indexed by work for the analysis pass."""

    def __init__(
        self,
        *,
        works: list[Work],
        versions: list[Version],
        submissions: list[Submission],
        claims: list[Claim],
        criticisms: list[Criticism],
        spans: list[EvidenceSpan],
    ) -> None:
        self.works = tuple(works)
        self.versions = tuple(versions)
        self.submissions = tuple(submissions)
        self.claims = tuple(claims)
        self.criticisms = tuple(criticisms)
        self.spans = tuple(spans)
        self.works_by_id = {work.id: work for work in works}
        work_of_version = {version.id: version.work_id for version in versions}
        self.work_of_claim = {
            claim.id: work_of_version[claim.version_id]
            for claim in claims
            if claim.version_id in work_of_version
        }
        self.spans_by_id = {span.id: span for span in spans}
        self.work_of_span = {
            span.id: work_of_version[span.version_id]
            for span in spans
            if span.version_id in work_of_version
        }
        submissions_by_work: dict[uuid.UUID, list[Submission]] = {}
        for submission in submissions:
            work_id = work_of_version.get(submission.version_id)
            if work_id is not None:
                submissions_by_work.setdefault(work_id, []).append(submission)
        self.submissions_by_work = {
            work_id: tuple(sorted(rows, key=_submission_order))
            for work_id, rows in submissions_by_work.items()
        }
        self.criticism_works = {
            criticism.id: self._works_for(criticism) for criticism in criticisms
        }

    def _works_for(self, criticism: Criticism) -> frozenset[uuid.UUID]:
        targets = {
            self.work_of_claim[claim_id]
            for claim_id in criticism.claim_ids
            if claim_id in self.work_of_claim
        }
        targets.update(
            self.work_of_span[span_id]
            for span_id in criticism.evidence_ids
            if span_id in self.work_of_span
        )
        return frozenset(targets)

    @property
    def paper_works(self) -> tuple[Work, ...]:
        """Works with a Submission, in a stable order."""
        works = (self.works_by_id[work_id] for work_id in self.submissions_by_work)
        return tuple(sorted(works, key=lambda work: (work.canonical_id, str(work.id))))

    @classmethod
    async def load(cls, store: Store, project_id: uuid.UUID) -> Corpus:
        return cls(
            works=await list_all(store.works, project_id),
            versions=await list_all(store.versions, project_id),
            submissions=await list_all(store.submissions, project_id),
            claims=await list_all(store.claims, project_id),
            criticisms=await list_all(store.criticisms, project_id),
            spans=await list_all(store.evidence_spans, project_id),
        )


def paper_title(
    work: Work, forum: str, titles: Mapping[str, str] | None = None
) -> str:
    """Best available display title for a work.

    The frozen domain model has no title field on ``Work``: importers keep
    display text in ``topic``, ``public_attribution`` or an alias, so the first
    non-empty one wins and the canonical id is the honest fallback. ``titles``
    (keyed by forum or canonical id) lets a caller supply the real title, e.g.
    from the source dataset's manifest.
    """
    if titles:
        for key in (forum, work.canonical_id):
            if titles.get(key):
                return titles[key]
    for value in (work.topic, work.public_attribution, *work.aliases):
        if value:
            return value
    return work.canonical_id


@dataclass(frozen=True)
class PaperRow:
    work: Work
    submission: Submission
    forum: str
    title: str
    year: int
    unresolved: tuple[Criticism, ...]
    weight: float


def _criticisms_by_work(corpus: Corpus) -> dict[uuid.UUID, list[Criticism]]:
    grouped: dict[uuid.UUID, list[Criticism]] = {}
    for criticism in corpus.criticisms:
        for work_id in corpus.criticism_works[criticism.id]:
            grouped.setdefault(work_id, []).append(criticism)
    return grouped


def rank_papers(
    corpus: Corpus, titles: Mapping[str, str] | None = None
) -> list[PaperRow]:
    """Papers by summed unresolved-criticism weight, then forum ascending.

    Every paper is ranked; one without attributed objections keeps weight 0.
    """
    grouped = _criticisms_by_work(corpus)
    rows: list[PaperRow] = []
    for work in corpus.paper_works:
        submission = corpus.submissions_by_work[work.id][0]
        forum = submission.forum or work.canonical_id
        unresolved = tuple(
            criticism
            for criticism in grouped.get(work.id, ())
            if is_unresolved(criticism.current_status)
        )
        rows.append(
            PaperRow(
                work=work,
                submission=submission,
                forum=forum,
                title=paper_title(work, forum, titles),
                year=submission.year,
                unresolved=unresolved,
                weight=sum(
                    objection_weight(c.severity, c.agreement, c.confidence)
                    for c in unresolved
                ),
            )
        )
    rows.sort(key=lambda row: (-row.weight, row.forum, str(row.work.id)))
    return rows


def year_counts(corpus: Corpus) -> dict[int, int]:
    """Papers per year, each counted once at its first submission year."""
    counts: dict[int, int] = {}
    for work in corpus.paper_works:
        year = corpus.submissions_by_work[work.id][0].year
        counts[year] = counts.get(year, 0) + 1
    return dict(sorted(counts.items()))


def _years_of(corpus: Corpus, criticism: Criticism) -> frozenset[int]:
    """Submission years a criticism belongs to, through its attributed works.

    A paper's year is its first submission year, matching ``year_counts``; a
    criticism targeting works in several years belongs to each of them.
    """
    return frozenset(
        corpus.submissions_by_work[work_id][0].year
        for work_id in corpus.criticism_works[criticism.id]
        if work_id in corpus.submissions_by_work
    )


def year_objection_counts(corpus: Corpus) -> dict[int, tuple[ObjectionCount, ...]]:
    """Unresolved taxonomy counts per submission year, years ascending.

    Each year's tuple follows ``objection_counts`` ordering (count desc, then
    code), and years without unresolved objections are omitted.
    """
    per_year: dict[int, list[Criticism]] = {}
    for criticism in corpus.criticisms:
        if not is_unresolved(criticism.current_status):
            continue
        for year in _years_of(corpus, criticism):
            per_year.setdefault(year, []).append(criticism)
    return {
        year: objection_counts(tuple(rows)) for year, rows in sorted(per_year.items())
    }


def year_mean_severity(corpus: Corpus) -> dict[int, float]:
    """Mean reviewer-criticism severity per submission year, rounded to 2 dp.

    Every reviewer criticism counts, whatever its status; years without any
    reviewer criticism are omitted.
    """
    severities: dict[int, list[int]] = {}
    for criticism in corpus.criticisms:
        if criticism.speaker_type != "reviewer":
            continue
        for year in _years_of(corpus, criticism):
            severities.setdefault(year, []).append(criticism.severity)
    return {
        year: round(sum(values) / len(values), 2)
        for year, values in sorted(severities.items())
    }


def papers_with_reviews(corpus: Corpus) -> int:
    """Papers with at least one reviewer criticism attributed to them.

    Attribution goes through the criticism's claim ids or evidence span ids,
    so a review that links to neither cannot be counted for a paper.
    """
    paper_ids = {work.id for work in corpus.paper_works}
    covered = {
        work_id
        for criticism in corpus.criticisms
        if criticism.speaker_type == "reviewer"
        for work_id in corpus.criticism_works[criticism.id]
        if work_id in paper_ids
    }
    return len(covered)


def objection_counts(criticisms: tuple[Criticism, ...]) -> tuple[ObjectionCount, ...]:
    """Taxonomy code occurrences over unresolved criticisms, count desc then code."""
    counts: dict[ObjectionCode, int] = {}
    for criticism in criticisms:
        if not is_unresolved(criticism.current_status):
            continue
        for code in dict.fromkeys(criticism.taxonomy):
            counts[code] = counts.get(code, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0].value))
    return tuple(ObjectionCount(code=code, count=count) for code, count in ordered)


def _objection_order(criticism: Criticism) -> tuple[float, tuple[str, ...], str, str]:
    return (
        -objection_weight(criticism.severity, criticism.agreement, criticism.confidence),
        tuple(sorted(code.value for code in criticism.taxonomy)),
        criticism.source_note,
        str(criticism.id),
    )


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def excerpt_from_text(data: bytes, span: EvidenceSpan) -> str | None:
    """The span's text taken verbatim from the retained artefact, or nothing.

    Candidates are generated liberally (character offsets, byte offsets, the
    whole text, paragraphs, lines) but only a candidate whose sha256 equals the
    span's ``text_digest`` is returned, so a bad offset can never become an
    invented quote.
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    candidates: list[str] = []
    if span.start_offset is not None and span.end_offset is not None:
        candidates.append(text[span.start_offset : span.end_offset])
        try:
            candidates.append(data[span.start_offset : span.end_offset].decode("utf-8"))
        except UnicodeDecodeError:
            pass
    candidates.append(text)
    candidates.extend(paragraph for paragraph in text.split("\n\n") if paragraph)
    candidates.extend(line for line in text.splitlines() if line)
    for candidate in candidates:
        for value in (candidate, candidate.strip()):
            if value and _digest(value) == span.text_digest:
                return value
    return None


async def _verified_excerpt(
    store: Store, corpus: Corpus, criticism: Criticism
) -> str | None:
    for span_id in sorted(criticism.evidence_ids, key=str):
        span = corpus.spans_by_id.get(span_id)
        if span is None:
            continue
        try:
            data = await store.artifacts.get(
                ArtifactRef(digest=span.artifact_digest, size=0, content_type="text/plain")
            )
        except (FileNotFoundError, KeyError):
            continue
        excerpt = excerpt_from_text(data, span)
        if excerpt is not None:
            return excerpt
    return None


async def collect_dossiers(
    store: Store, corpus: Corpus, ranked: list[PaperRow]
) -> tuple[PaperDossier, ...]:
    dossiers: list[PaperDossier] = []
    for rank, row in enumerate(ranked, start=1):
        objections: list[ObjectionDetail] = []
        for criticism in sorted(row.unresolved, key=_objection_order):
            objections.append(
                ObjectionDetail(
                    criticism_id=criticism.id,
                    codes=tuple(code.value for code in criticism.taxonomy),
                    status=criticism.current_status.value,
                    severity=criticism.severity,
                    agreement=criticism.agreement,
                    confidence=criticism.confidence,
                    weight=objection_weight(
                        criticism.severity, criticism.agreement, criticism.confidence
                    ),
                    source_note=criticism.source_note,
                    excerpt=await _verified_excerpt(store, corpus, criticism),
                )
            )
        dossiers.append(
            PaperDossier(
                rank=rank,
                work_id=row.work.id,
                forum=row.forum,
                title=row.title,
                year=row.year,
                venue=row.submission.venue,
                weight=row.weight,
                unresolved=len(row.unresolved),
                objections=tuple(objections),
            )
        )
    return tuple(dossiers)


class CorpusReport(AnalysisReport):
    """An ``AnalysisReport`` carrying the dossier details alongside it.

    ``dossiers`` is excluded from serialization, so ``model_dump_json`` yields
    exactly the frozen ``AnalysisReport`` shape.
    """

    dossiers: tuple[PaperDossier, ...] = Field(default=(), exclude=True)


async def build_report(
    store: Store,
    project_id: uuid.UUID,
    top_n: int = 10,
    *,
    exclusions: Mapping[str, int] | None = None,
    titles: Mapping[str, str] | None = None,
    generated_at: datetime | None = None,
) -> AnalysisReport:
    """Build the report and attach the top-n dossiers for the exporter.

    ``exclusions`` passes through the importer report's reason counts;
    ``titles`` supplies display titles the store does not carry; ``generated_at``
    is injectable for reproducible exports.
    """
    if top_n < 0:
        raise ValueError("top_n must be non-negative")
    corpus = await Corpus.load(store, project_id)
    ranked = rank_papers(corpus, titles)
    top_rows = ranked[:top_n]
    return CorpusReport(
        generated_at=generated_at if generated_at is not None else utc_now(),
        total_papers=len(corpus.paper_works),
        papers_with_reviews=papers_with_reviews(corpus),
        reviews_total=sum(
            1 for criticism in corpus.criticisms if criticism.speaker_type == "reviewer"
        ),
        by_year=year_counts(corpus),
        by_objection=objection_counts(corpus.criticisms),
        by_year_objection=year_objection_counts(corpus),
        mean_severity_by_year=year_mean_severity(corpus),
        top=tuple(
            PaperRank(
                rank=rank,
                work_id=row.work.id,
                forum=row.forum,
                title=row.title,
                year=row.year,
                unresolved=len(row.unresolved),
                weight=row.weight,
            )
            for rank, row in enumerate(top_rows, start=1)
        ),
        exclusions=dict(sorted((exclusions or {}).items())),
        dossiers=await collect_dossiers(store, corpus, top_rows),
    )
