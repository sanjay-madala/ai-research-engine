# SecondLook: research-engine slice 1

A research engine that rediscovers overlooked science: it follows a claim from a
conference rejection through criticism, later work, a proposed discriminating
experiment and an independent verdict. This repository is **slice 1** (the
vertical slice from spec §18.1) of the specification in
`docs/specs/2026-12-16-secondlook-spec.md`.

## Stack

- Backend: Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2.0 async, Alembic, PostgreSQL + pgvector
- Web: React + TypeScript (Vite), vitest + Testing Library
- Artefacts: content-addressed store (local filesystem adapter; S3 adapter verified with moto)
- Contracts: frozen domain types, state machines and store interfaces in `backend/app/domain/` and `backend/app/store/base.py`

## Layout

```
backend/
  app/
    domain/      frozen types, state machines, errors
    shared/      rights, idempotency, scoring
    store/       repository + artefact interfaces, Postgres implementation, replay guard
    ingest/      source adapters IN-01..IN-06, coverage, fixture corpus
    extract/     claim/criticism extraction, numerical pass
    lineage/     version matching, family merges, staleness propagation
    discovery/   seven strategies, RRF retrieval, generation, skeptic, novelty, priority
    experiment/  protocol validation, inventory oracles (§17)
    api/         route modules per slice
  migrations/    Alembic
  tests/         unit + integration (Postgres)
web/             decision brief, candidate list, claim viewer
docs/            specification copy and contracts (API, UI, test ids, decisions)
```

## Run

```bash
docker compose up -d --wait db          # PostgreSQL 16 + pgvector on :54329
cd backend && uv sync
uv run alembic upgrade head             # schema
uv run uvicorn app.main:app --reload     # API on :8000 (lifespan builds the store)

cd web && npm install && npm run dev    # UI on :5173
```

Environment: `DATABASE_URL` (default
`postgresql+asyncpg://secondlook:secondlook@localhost:54329/secondlook_a`),
`SL_ARTIFACT_DIR`, optional `SL_CORPUS_DIR`, `VITE_API_BASE_URL`.

## Verify

```bash
make verify        # backend: ruff + mypy strict + pytest; web: typecheck + vitest + build
```

Integration tests run against a real PostgreSQL database:
`DATABASE_URL=postgresql+asyncpg://secondlook:secondlook@localhost:54329/secondlook_test cd backend && uv run pytest tests/integration`.

## What the engine does

- Imports a pinned corpus (fixture-first adapters), reconciles manifests and
  counts, records per-artefact rights, and reports every exclusion.
- Seals snapshots with state-, rights- and cutoff-aware manifests, and refuses
  post-cutoff evidence in replay.
- Extracts claims and objections, keeps reviewer text, author replies and the
  engine's inference separate, and propagates corrections only to dependent
  claims.
- Generates ranked, deduplicated discovery candidates from seven strategies
  with reciprocal-rank fusion, a hard-incompatibility screen, a separate
  skeptic pass, novelty gating and the §7.4 priority score.
- Validates and registers experiment protocols immutably.
- Ships two independently written inventory oracles that agree on the §17
  fixture and randomized cases.
- Serves decision briefs, candidate lists and a claim viewer in the web app.
- Fetches live sources: arXiv and OpenAlex over their public APIs, OpenReview
  with `OPENREVIEW_TOKEN` (anonymous calls hit a bot challenge), HF seed over
  public HTTP; recorded payloads remain the default test path.
- Parses real PDFs with pypdf text and pdfplumber tables, plus a GROBID TEI
  adapter behind `GROBID_URL`.
- Packs long-context requests per spec §8.1 (manifest, mechanism partitioning,
  cost cap) and ships a provider-neutral OpenAI-compatible model gateway with
  registered tokenizers and usage accounting.

## Not yet wired

Deferred by `docs/contracts/api-contract.md`: run execution and cancellation,
finding reviews, evaluation locking and exports; real login (dev auth via
`X-Actor`/`X-Role`); Playwright E2E. Import job status is process-local.

The live fetcher, PDF parsers, context packer and model gateway are libraries
with no production caller yet (documented in R17-R19); real model calls
require `SL_MODEL_API_KEY`, and the live source smoke tests run only with
`SL_LIVE=1`.

## Contracts

`docs/contracts/` holds the API contract, UI contract, test-id contract and the
decision log (rulings R1–R16) that every slice was built against.
