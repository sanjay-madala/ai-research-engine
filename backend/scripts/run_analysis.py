"""Run the corpus analysis and export its dossiers against the slice database.

Usage:
  cd backend && uv run python -m scripts.run_analysis \
      --project-id <uuid> --out ../scratch/analysis [--top-n 10] \
      [--exclusions report.json] [--seed-dir ../scratch/hf-seed]

``DATABASE_URL`` selects the database (default: the slice database from
``app/runtime.py``). ``--exclusions`` reads the importer's JSON report, either
a flat ``{reason: count}`` object or an object with an ``exclusions`` key, and
passes its counts through to ``report.json``. ``--seed-dir`` joins display
titles from the seed's ``manifest.jsonl``, since the frozen ``Work`` model has
no title field.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from pathlib import Path

from app.analysis.base import AnalysisReport
from app.analysis.dossier import enrich_dossiers, export_report
from app.analysis.report import build_report
from app.runtime import build_store_from_env


def load_exclusions(path: Path | None) -> dict[str, int] | None:
    if path is None:
        return None
    payload = json.loads(path.read_text())
    if isinstance(payload, dict) and isinstance(payload.get("exclusions"), dict):
        payload = payload["exclusions"]
    if not isinstance(payload, dict):
        raise SystemExit(f"{path}: expected an object of reason -> count")
    return {str(reason): int(count) for reason, count in payload.items()}


def load_titles(seed_dir: Path | None) -> dict[str, str] | None:
    if seed_dir is None:
        return None
    titles: dict[str, str] = {}
    for line in (seed_dir / "manifest.jsonl").read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        forum, title = row.get("forum"), row.get("title")
        if isinstance(forum, str) and isinstance(title, str) and title.strip():
            titles[forum] = title.strip()
    return titles


def summary_lines(report: AnalysisReport, out_dir: Path, written: int) -> list[str]:
    years = ", ".join(f"{year}:{count}" for year, count in report.by_year.items())
    objections = ", ".join(
        f"{item.code.value}:{item.count}" for item in report.by_objection[:5]
    )
    lines = [
        f"papers: {report.total_papers} ({report.papers_with_reviews} with reviews)",
        f"reviews: {report.reviews_total}",
        f"years: {years or 'none'}",
        f"top objections: {objections or 'none'}",
    ]
    lines.extend(
        f"  {paper.rank:>2}. {paper.weight:5.2f}  {paper.forum}  {paper.title}"
        for paper in report.top
    )
    lines.append(f"wrote {written} files to {out_dir}")
    return lines


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-id", required=True, type=uuid.UUID)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--top-n", type=int, default=10)
    parser.add_argument("--exclusions", type=Path, default=None)
    parser.add_argument("--seed-dir", type=Path, default=None)
    args = parser.parse_args()

    store = build_store_from_env()
    try:
        report = await build_report(
            store,
            args.project_id,
            top_n=args.top_n,
            exclusions=load_exclusions(args.exclusions),
            titles=load_titles(args.seed_dir),
        )
        details = await enrich_dossiers(store, args.project_id, getattr(report, "dossiers", ()))
        written = export_report(report, args.out, dossiers=details)
    finally:
        await store.dispose()

    print("\n".join(summary_lines(report, args.out, len(written))))


if __name__ == "__main__":
    asyncio.run(main())
