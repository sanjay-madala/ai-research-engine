"""Import the real HF seed into the slice database (Task H; ruling R20).

Reads ``manifest.jsonl`` and ``dataset.jsonl`` from the seed directory, imports
every verified row as Work/Version/Submission/EvidenceSpan/Claim/Criticism
records through the project-scoped idempotency store, and writes the JSON
report with the exclusions by reason.

Usage:
  cd backend && uv run python -m scripts.import_real_seed \
      --seed-dir ../scratch/hf-seed --report ../.superpowers/reports/task-H-import.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import uuid
from pathlib import Path

from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.ingest.real_seed import RealSeedCorpus, RealSeedImporter
from app.store.artifacts import LocalFileArtifactStore
from app.store.postgres import PostgresStore

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
DEFAULT_SEED_DIR = REPO_ROOT / "scratch" / "hf-seed"
DEFAULT_DATABASE_URL = (
    "postgresql+asyncpg://secondlook:secondlook@localhost:54329/secondlook_test"
)
DEFAULT_PROJECT = "real-seed"
DEFAULT_REPORT = REPO_ROOT / ".superpowers" / "reports" / "task-H-import.json"
DEFAULT_ARTIFACTS_DIR = REPO_ROOT / "scratch" / "artifacts" / "real-seed"


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import the real HF seed into the store.")
    parser.add_argument("--seed-dir", type=Path, default=DEFAULT_SEED_DIR)
    parser.add_argument(
        "--database-url", default=os.environ.get("DATABASE_URL", DEFAULT_DATABASE_URL)
    )
    parser.add_argument("--project-name", default=DEFAULT_PROJECT)
    parser.add_argument("--project-id", type=uuid.UUID, default=None)
    parser.add_argument("--report", type=Path, default=DEFAULT_REPORT)
    parser.add_argument("--artifacts-dir", type=Path, default=DEFAULT_ARTIFACTS_DIR)
    parser.add_argument(
        "--migrate", action="store_true", help="apply the Alembic migrations before importing"
    )
    return parser.parse_args(argv)


def _migrate(database_url: str) -> None:
    from alembic import command
    from alembic.config import Config

    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url)
    command.upgrade(config, "head")


async def _run(args: argparse.Namespace) -> dict[str, object]:
    if args.migrate:
        _migrate(args.database_url)
    project_id: uuid.UUID = args.project_id or uuid.uuid5(
        uuid.NAMESPACE_URL, f"secondlook:project:{args.project_name}"
    )
    engine = create_async_engine(args.database_url)
    try:
        store = PostgresStore(
            async_sessionmaker(engine, expire_on_commit=False),
            artifacts=LocalFileArtifactStore(args.artifacts_dir),
        )
        report = await RealSeedImporter(store, project_id=project_id).import_corpus(
            RealSeedCorpus(args.seed_dir)
        )
    finally:
        await engine.dispose()
    payload = report.to_json()
    payload["project_id"] = str(project_id)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    return payload


def main(argv: list[str] | None = None) -> None:
    payload = asyncio.run(_run(_parse_args(argv)))
    summary = {
        key: payload[key]
        for key in (
            "project_id",
            "rows_read",
            "imported",
            "replayed",
            "excluded",
            "exclusions",
            "by_year",
            "records",
        )
    }
    print(json.dumps(summary, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
