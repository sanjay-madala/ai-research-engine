"""Pull a bounded live sample from the sources that need no account.

Uses the real adapters (not curl): arXiv and OpenAlex are fetched through
HttpxFetcher with pacing. OpenReview is skipped with an explicit reason when
OPENREVIEW_TOKEN is absent. The HF seed is pulled only when --hf-seed-url is
given (public dataset file URL).

Usage:
  cd backend && uv run python -m scripts.live_corpus_pull \
      --query "agent memory" --limit 3 --out ../scratch/live-corpus
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from app.ingest.arxiv import ArxivAdapter
from app.ingest.hf_seed import HuggingFaceSeedAdapter
from app.ingest.http import LiveSourceSettings, RateLimit
from app.ingest.http_client import HttpxFetcher
from app.ingest.openalex import OpenAlexAdapter
from app.ingest.openreview import OpenReviewAdapter


async def _pull(name: str, adapter, out: Path, limit: int) -> dict[str, object]:
    page = await adapter.discover()
    records = []
    for external_id in page.external_ids[:limit]:
        raw = await adapter.fetch_metadata(external_id)
        normalized = await adapter.normalize(raw)
        records.append(normalized.model_dump(mode="json"))
    target = out / f"{name}.jsonl"
    target.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in records))
    return {
        "source": name,
        "discovered": len(page.external_ids),
        "kept": len(records),
        "upstream_revision": page.upstream_revision,
        "file": str(target),
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--query", default="agent memory")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--out", default="../scratch/live-corpus")
    parser.add_argument("--hf-seed-url", default=None)
    args = parser.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    settings = LiveSourceSettings.from_env()
    fetcher = HttpxFetcher(settings, default_rate_limit=RateLimit(requests_per_second=0.5))
    summary: list[dict[str, object]] = []
    try:
        arxiv = ArxivAdapter(fetcher=fetcher, query=args.query)
        summary.append(await _pull("arxiv", arxiv, out, args.limit))

        openalex = OpenAlexAdapter(fetcher=fetcher, query=args.query)
        summary.append(await _pull("openalex", openalex, out, args.limit))

        if settings.openreview_token:
            openreview = OpenReviewAdapter(fetcher=fetcher)
            summary.append(await _pull("openreview", openreview, out, args.limit))
        else:
            summary.append({"source": "openreview", "skipped": "OPENREVIEW_TOKEN not set"})

        if args.hf_seed_url:
            seed = HuggingFaceSeedAdapter(fetcher=fetcher, seed_url=args.hf_seed_url)
            summary.append(await _pull("hf_seed", seed, out, args.limit))
        else:
            summary.append({"source": "hf_seed", "skipped": "--hf-seed-url not given"})
    finally:
        fetcher.close()

    (out / "summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True))
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
