"""Markdown dossiers and the analysis export (R21, spec section 13).

``export_report`` writes ``report.json``, an ``index.md`` ranking table and one
Markdown dossier per top-ranked paper. Output is deterministic: files are named
by rank and forum, every collection is already sorted, and no timestamp enters
a file name. A dossier quotes review text only when the quote was taken from
the retained artefact and verified against the evidence span's text digest.

A dossier is a one-page decision record: the paper's abstract excerpt, the
official decision, the meta-review excerpt, the OpenReview forum link, an
arXiv identifier or code repository when one was persisted, severity statistics
for the reviewer ratings and the three strongest unresolved objections with
their full verbatim excerpts. Each section is omitted when its data is absent -
never filled with placeholder text or an invented quote.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import quote

from app.analysis.base import AnalysisReport
from app.domain.types import Claim, Criticism
from app.store.base import ArtifactRef, Store

if TYPE_CHECKING:
    from app.analysis.report import Corpus

_UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")
_OPENREVIEW_FORUM = "https://openreview.net/forum?id={forum}"
_ARXIV_ID = re.compile(
    r"^(?:arxiv:)?(?:\d{4}\.\d{4,5}(?:v\d+)?|[a-z][a-z-]*(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?$",
    re.IGNORECASE,
)
_HTTP_URL = re.compile(r"^https?://", re.IGNORECASE)
_CODE_HOST = re.compile(
    r"^https?://(?:www\.)?(?:github\.com|gitlab\.com|bitbucket\.org|huggingface\.co|zenodo\.org)/",
    re.IGNORECASE,
)
MAX_OBJECTIONS = 3
ABSTRACT_LIMIT = 600


@dataclass(frozen=True)
class ObjectionDetail:
    """One unresolved criticism with a verified verbatim excerpt, if any."""

    criticism_id: uuid.UUID
    codes: tuple[str, ...]
    status: str
    severity: int
    agreement: int
    confidence: int
    weight: float
    source_note: str
    excerpt: str | None


@dataclass(frozen=True)
class PaperDossier:
    """Everything a per-paper dossier needs; built from the store by the report.

    The optional fields carry data the frozen domain model already stores:

    - ``abstract``: an excerpt of retained abstract text (the real-seed importer
      persists the abstract as its claims' text and as a text artefact);
    - ``decision``: the official decision string (``Submission.original_decision``);
    - ``meta_review``: the retained meta-review excerpt (the ``meta_review``
      speaker's evidence span);
    - ``arxiv_id``: an arXiv alias (the real-seed importer stores the row's
      ``arxiv_id`` in ``Work.aliases``);
    - ``code_url``: a code location an importer persisted in an existing field.
      The real-seed importer does not persist one, so it stays absent there.
    """

    rank: int
    work_id: uuid.UUID
    forum: str
    title: str
    year: int
    venue: str
    weight: float
    unresolved: int
    objections: tuple[ObjectionDetail, ...]
    abstract: str | None = None
    decision: str | None = None
    meta_review: str | None = None
    arxiv_id: str | None = None
    code_url: str | None = None


@dataclass(frozen=True)
class SeverityStats:
    """Count, minimum, mean and maximum of the objections' severity ratings."""

    count: int
    minimum: int
    mean: float
    maximum: int


def forum_url(forum: str) -> str:
    """The OpenReview forum URL for a forum ID."""
    return _OPENREVIEW_FORUM.format(forum=quote(forum, safe=""))


def strongest_objections(
    objections: tuple[ObjectionDetail, ...], limit: int = MAX_OBJECTIONS
) -> tuple[ObjectionDetail, ...]:
    """The strongest objections first: weight desc, then stable tie-breakers.

    The order does not depend on the input order, so two dossiers with the same
    objections always render identically.
    """
    ordered = sorted(
        objections,
        key=lambda objection: (
            -objection.weight,
            objection.codes,
            objection.source_note,
            str(objection.criticism_id),
        ),
    )
    return tuple(ordered[:limit])


def severity_stats(objections: tuple[ObjectionDetail, ...]) -> SeverityStats | None:
    """Severity statistics over the objections, or nothing when there are none."""
    if not objections:
        return None
    severities = [objection.severity for objection in objections]
    return SeverityStats(
        count=len(severities),
        minimum=min(severities),
        mean=round(sum(severities) / len(severities), 2),
        maximum=max(severities),
    )


def arxiv_id_from_aliases(aliases: tuple[str, ...]) -> str | None:
    """The first alias shaped like an arXiv identifier, without its prefix."""
    for alias in aliases:
        value = alias.strip()
        if _ARXIV_ID.match(value):
            return re.sub(r"^arxiv:", "", value, flags=re.IGNORECASE)
    return None


def code_url_from_aliases(aliases: tuple[str, ...]) -> str | None:
    """The first alias that is a URL on a known code host, if any."""
    for alias in aliases:
        value = alias.strip()
        if _HTTP_URL.match(value) and _CODE_HOST.match(value):
            return value
    return None


def abstract_excerpt(claims: Sequence[Claim], limit: int = ABSTRACT_LIMIT) -> str | None:
    """Verbatim abstract sentences from retained claims, bounded to ``limit``.

    Claim text keeps the original abstract wording, so the joined sentences are
    a real excerpt. When the joined text is too long it is cut after the last
    complete sentence inside the limit (or the last whole word), never mid-word
    and never with invented punctuation.
    """
    text = " ".join(claim.text.strip() for claim in claims if claim.text.strip())
    if not text:
        return None
    if len(text) <= limit:
        return text
    cut = text.rfind(". ", 0, limit)
    if cut >= 0:
        return text[: cut + 1]
    return text[:limit].rsplit(" ", 1)[0]


async def _verified_excerpt(store: Store, corpus: Corpus, criticism: Criticism) -> str | None:
    from app.analysis.report import excerpt_from_text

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


async def enrich_dossiers(
    store: Store,
    project_id: uuid.UUID,
    dossiers: tuple[PaperDossier, ...],
) -> tuple[PaperDossier, ...]:
    """Fill the optional dossier sections from records the store already holds.

    The project corpus is read with the report's own indexing (a local import
    keeps the module dependency one-way at load time). For each dossier:

    - ``decision``: the official decision of its submission (the one matching
      the dossier's forum, else the first by year, forum and id);
    - ``abstract``: verbatim claim sentences extracted from the retained
      abstract document;
    - ``meta_review``: the verified excerpt of an attributed meta-review
      criticism (omitted when no span resolves against the retained text);
    - ``arxiv_id`` / ``code_url``: Work aliases shaped like an arXiv ID or a URL
      on a code host. The real-seed importer persists the arXiv ID in aliases
      and no code URL at all, so the code line is absent for that corpus.

    Values already present on the dossier win; output order matches the input.
    """
    from app.analysis.report import Corpus

    corpus = await Corpus.load(store, project_id)
    enriched: list[PaperDossier] = []
    for dossier in dossiers:
        work = corpus.works_by_id.get(dossier.work_id)
        version_ids = {
            version.id for version in corpus.versions if version.work_id == dossier.work_id
        }
        submissions = corpus.submissions_by_work.get(dossier.work_id, ())
        submission = next(
            (item for item in submissions if item.forum == dossier.forum),
            submissions[0] if submissions else None,
        )
        claims = sorted(
            (claim for claim in corpus.claims if claim.version_id in version_ids),
            key=lambda claim: (claim.created_at, str(claim.id)),
        )
        meta_review = None
        for criticism in corpus.criticisms:
            if criticism.speaker_type != "meta_review":
                continue
            if dossier.work_id not in corpus.criticism_works[criticism.id]:
                continue
            meta_review = await _verified_excerpt(store, corpus, criticism)
            break
        aliases = work.aliases if work is not None else ()
        enriched.append(
            replace(
                dossier,
                abstract=(
                    dossier.abstract
                    if _present(dossier.abstract)
                    else abstract_excerpt(claims)
                ),
                decision=(
                    dossier.decision
                    if _present(dossier.decision)
                    else ((submission.original_decision or None) if submission else None)
                ),
                meta_review=(
                    dossier.meta_review if _present(dossier.meta_review) else meta_review
                ),
                arxiv_id=(
                    dossier.arxiv_id
                    if _present(dossier.arxiv_id)
                    else arxiv_id_from_aliases(aliases)
                ),
                code_url=(
                    dossier.code_url
                    if _present(dossier.code_url)
                    else code_url_from_aliases(aliases)
                ),
            )
        )
    return tuple(enriched)


def dossier_filename(dossier: PaperDossier) -> str:
    safe_forum = _UNSAFE_FILENAME.sub("_", dossier.forum).strip("_") or "unknown"
    return f"dossier-{dossier.rank}-{safe_forum}.md"


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _quote(text: str) -> list[str]:
    return [f"> {line}" if line else ">" for line in text.splitlines()]


def _present(text: str | None) -> bool:
    return text is not None and bool(text.strip())


def render_dossier(dossier: PaperDossier) -> str:
    lines = [
        f"# {dossier.rank}. {dossier.title}",
        "",
        f"- forum: {dossier.forum}",
    ]
    if dossier.forum:
        lines.append(f"- openreview: {forum_url(dossier.forum)}")
    lines += [
        f"- year: {dossier.year}",
        f"- venue: {dossier.venue}",
    ]
    if _present(dossier.decision):
        lines.append(f"- official decision: {_one_line(dossier.decision or '')}")
    if _present(dossier.arxiv_id):
        lines.append(f"- arXiv: {(dossier.arxiv_id or '').strip()}")
    if _present(dossier.code_url):
        lines.append(f"- code: {(dossier.code_url or '').strip()}")
    lines += [
        f"- weight: {dossier.weight:.2f}",
        f"- unresolved objections: {dossier.unresolved}",
    ]
    stats = severity_stats(dossier.objections)
    if stats is not None:
        lines.append(
            f"- reviewer ratings: {stats.count}"
            f" (min {stats.minimum}, mean {stats.mean:.2f}, max {stats.maximum})"
        )
    lines.append("")

    if _present(dossier.abstract):
        lines += ["## Abstract", "", *_quote((dossier.abstract or "").strip()), ""]
    if _present(dossier.meta_review):
        lines += ["## Meta-review", "", *_quote((dossier.meta_review or "").strip()), ""]

    lines += ["## Objections", ""]
    if not dossier.objections:
        lines += ["No unresolved objections were recorded for this paper.", ""]
    selected = strongest_objections(dossier.objections)
    if len(selected) < len(dossier.objections):
        lines += [
            (
                f"Showing the {len(selected)} strongest of {len(dossier.objections)}"
                " unresolved objections."
            ),
            "",
        ]
    for position, objection in enumerate(selected, start=1):
        codes = ", ".join(objection.codes) if objection.codes else "uncoded"
        lines += [
            f"### {position}. {codes}",
            "",
            f"- status: {objection.status}",
            (
                f"- severity: {objection.severity}, agreement: {objection.agreement},"
                f" confidence: {objection.confidence} (weight {objection.weight:.2f})"
            ),
            f"- source note: {_one_line(objection.source_note)}",
        ]
        if objection.excerpt is not None:
            lines += ["- excerpt:", "", *_quote(objection.excerpt)]
        else:
            lines.append("- excerpt: unavailable (no verified evidence span)")
        lines.append("")
    return "\n".join(lines)


def render_index(report: AnalysisReport, dossiers: tuple[PaperDossier, ...]) -> str:
    by_rank = {dossier.rank: dossier for dossier in dossiers}
    lines = [
        "# Analysis index",
        "",
        f"- generated: {report.generated_at.isoformat()}",
        f"- papers: {report.total_papers}",
        f"- papers with reviews: {report.papers_with_reviews}",
        f"- reviews: {report.reviews_total}",
        "",
        "| rank | forum | year | weight | unresolved | title | dossier |",
        "|---:|---|---:|---:|---:|---|---|",
    ]
    for paper in report.top:
        dossier = by_rank.get(paper.rank)
        filename = dossier_filename(dossier) if dossier is not None else "-"
        title = paper.title.replace("|", "\\|")
        lines.append(
            f"| {paper.rank} | {paper.forum} | {paper.year} | {paper.weight:.2f}"
            f" | {paper.unresolved} | {title} | {filename} |"
        )
    lines.append("")
    return "\n".join(lines)


def _attached_dossiers(report: AnalysisReport) -> tuple[PaperDossier, ...]:
    return cast(tuple[PaperDossier, ...], getattr(report, "dossiers", ()))


def export_report(
    report: AnalysisReport,
    out_dir: Path,
    dossiers: tuple[PaperDossier, ...] | None = None,
) -> tuple[Path, ...]:
    """Write the JSON report, the index and the dossiers; return the paths.

    ``dossiers`` defaults to the details attached by ``build_report`` (excluded
    from the report's serialized form). A bare ``AnalysisReport`` still exports
    the JSON report and index, with dossiers limited to the ranked summary.
    """
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    details = dossiers if dossiers is not None else _attached_dossiers(report)

    written: list[Path] = []
    report_path = target / "report.json"
    report_path.write_text(report.model_dump_json(indent=2) + "\n")
    written.append(report_path)

    if not details:
        details = tuple(
            PaperDossier(
                rank=paper.rank,
                work_id=paper.work_id,
                forum=paper.forum,
                title=paper.title,
                year=paper.year,
                venue="unknown",
                weight=paper.weight,
                unresolved=paper.unresolved,
                objections=(),
            )
            for paper in report.top
        )

    for dossier in details:
        path = target / dossier_filename(dossier)
        path.write_text(render_dossier(dossier))
        written.append(path)

    index_path = target / "index.md"
    index_path.write_text(render_index(report, details))
    written.append(index_path)
    return tuple(written)
