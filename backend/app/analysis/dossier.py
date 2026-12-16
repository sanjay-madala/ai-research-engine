"""Markdown dossiers and the analysis export (R21).

``export_report`` writes ``report.json``, an ``index.md`` ranking table and one
Markdown dossier per top-ranked paper. Output is deterministic: files are named
by rank and forum, every collection is already sorted, and no timestamp enters
a file name. A dossier quotes review text only when the quote was taken from
the retained artefact and verified against the evidence span's text digest.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from app.analysis.base import AnalysisReport

_UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]+")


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
    """Everything a per-paper dossier needs; built from the store by the report."""

    rank: int
    work_id: uuid.UUID
    forum: str
    title: str
    year: int
    venue: str
    weight: float
    unresolved: int
    objections: tuple[ObjectionDetail, ...]


def dossier_filename(dossier: PaperDossier) -> str:
    safe_forum = _UNSAFE_FILENAME.sub("_", dossier.forum).strip("_") or "unknown"
    return f"dossier-{dossier.rank}-{safe_forum}.md"


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _quote(text: str) -> list[str]:
    return [f"> {line}" if line else ">" for line in text.splitlines()]


def render_dossier(dossier: PaperDossier) -> str:
    lines = [
        f"# {dossier.rank}. {dossier.title}",
        "",
        f"- forum: {dossier.forum}",
        f"- year: {dossier.year}",
        f"- venue: {dossier.venue}",
        f"- weight: {dossier.weight:.2f}",
        f"- unresolved objections: {dossier.unresolved}",
        "",
        "## Objections",
        "",
    ]
    if not dossier.objections:
        lines += ["No unresolved objections were recorded for this paper.", ""]
    for position, objection in enumerate(dossier.objections, start=1):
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
