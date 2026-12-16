# Slice 1 decisions

Intake answers and controller rulings. Every implementer reads this file; only
the orchestrator edits it.

## Intake answers (user)

| Question | Answer |
|---|---|
| Scope depth | First vertical slice (spec §18.1 five-day slice) |
| Stack | Follow spec §14: React+TS, FastAPI+Pydantic, PostgreSQL+pgvector, S3-compatible artefacts, OTel |
| Swarm size | 4 implementers |
| Corpus data | Fixtures first; adapters built to the §4.1 contracts; live fetch behind a flag |

## Rulings

| # | Ruling | Why | Cost if wrong |
|---|---|---|---|
| R1 | No git worktrees. Parallel agents share one tree with strict, disjoint directory ownership and frozen contracts. | Task-tool subagents share one filesystem; worktrees add merge overhead the contracts already prevent. | Two agents edit one file: detected at integration, rework one slice. |
| R2 | One Postgres instance, one database per slice (`secondlook_a` … `secondlook_d`, `secondlook_test`). | Parallel migrations and tests never collide. | Shared DB would serialize the swarm and corrupt each other's tests. |
| R3 | Artefact store: local filesystem adapter for dev/tests, S3 adapter verified with moto. MinIO is not pullable in this environment. | Same protocol, no server dependency. | If S3 semantics differ, the moto tests miss them; recheck against a real bucket at deployment. |
| R4 | Dev auth is a dependency reading `X-Actor` and `X-Role` headers with role checks per operation; real login is deferred. | The slice exercises role enforcement without an identity provider. | A login slice must later replace the dependency, not the checks. |
| R5 | Deferred API endpoints are documented as out of scope, never stubbed with placeholder responses. | Working code or an honest scope statement. | Callers may expect endpoints that do not exist; the contract doc says which. |
| R6 | No real LLM calls in the slice. Model tasks run behind a `ModelCaller` protocol with a deterministic fixture implementation; the model gateway is out of scope. | Reproducible tests and no budget spend. | Real-model behaviour is unverified until the gateway slice. |
| R7 | Parser input in the slice is text/markdown fixtures through a `DocumentParser` protocol; PDF/GROBID parsing is deferred. | GROBID is heavy; the pipeline contract is what the slice proves. | PDF-specific extraction defects surface later. |
| R8 | ORM: SQLAlchemy 2.0 async + Alembic migrations. Pydantic models from `app/domain/types.py` are stored as JSONB payloads with indexed envelope columns (`id`, `project_id`, `revision`, `created_at`, plus per-table unique keys). | One generic repository implementation; schema evolves without migrations per field. | Querying inside payloads needs expression indexes later. |
| R9 | `app/api/router.py`, `app/domain/*`, `app/shared/*`, `app/store/base.py`, `tests/support/*` are orchestrator-owned and frozen for implementers. | Prevents contract drift mid-wave. | An agent blocked on a contract reports NEEDS_CONTEXT instead of guessing. |
| R10 | UI verification in this slice is vitest + Testing Library with a mocked fetch layer; Playwright E2E is deferred to the next slice. | No deployed server in wave 2; component behaviour is testable. | Browser-level regressions unverified until E2E lands. |
| R11 | `IdempotencyStore` is async and project-scoped: `get(project_id, key)` / `put(record)` with `project_id` on the record. Forwards A's postgres guard and every slice's route module to the new contract. | Idempotency is I/O; a sync protocol forced a non-durable cache in A. | If a slice ignores the change, mypy strict fails on its routes. |
| R12 | Contract amendment from the UI review: `Candidate` gains `band`, `abstain_reason`, `confidence_low/high`; the claim-evidence response gains `official_decision`, `replies` and `version_differences` (`VersionDifference` model). Owners C, D and UI resume to populate and consume them. | The UI was deriving a shared threshold and had no source for abstention or official-rationale data (spec §13). | If skipped, the brief and claim viewer ship with fallbacks that duplicate shared concepts. |
| R13 | `IdempotencyStore` gains `run_once(record, action)` with a single-execution guarantee, and `canonical_request_digest` becomes the one digest canonicalization. All four route slices switch to it; the Postgres implementation adapts its existing atomic `run_once`. | Four idempotency implementations (one atomic) could double-reserve budget and create duplicate Works under concurrent replays. | A concurrent duplicate import can still double-charge. |
| R14 | The candidate state machine moves into `app/domain/states.py` (`MACHINES["candidate"]`); the discovery slice uses `check_transition` instead of a private copy. | The shared module is the single source of truth for state machines; a private copy drifts. | Disposition transitions diverge from the spec's table. |
| R15 | One shared `NotFound` in `app/domain/errors.py`; slices import it and delete private copies. | Two NotFound classes with different constructors is contract drift. | Error codes diverge again. |
| R16 | Snapshot sealing requires the uses a snapshot implies: `metadata_indexing`, `local_storage`, `model_processing` and `excerpting` must be allowed; `execution`, `external_model_transfer` and `redistribution` are not implied by an internal-pilot snapshot. The corpus fixtures declare this policy explicitly as synthetic fixture terms; real artefacts keep their own per-artefact decisions. | Every fixture declared model_processing/excerpting unknown, so sealed snapshots over the real corpus were empty by accident, not by policy. | If a real corpus denies those uses, its records are excluded with a reason, which is the intended behaviour. |
| R17 | Live corpus: arXiv and OpenAlex fetch live (public APIs); OpenReview live fetch is token-gated (`OPENREVIEW_TOKEN`) because the venue answers unauthenticated API calls with a bot challenge (403); HF seed reads public HTTP URLs. Recorded payloads stay the default test path; live tests are opt-in (`SL_LIVE=1`). | The real decision is whether the adapters speak to real endpoints, and not every endpoint allows anonymous access. | If the token is absent, OpenReview imports remain fixture-only with an explicit reason. |
| R18 | PDF parsing: pypdf text plus pdfplumber tables is the primary "GROBID or equivalent" parser (spec §14); a GROBID TEI adapter ships behind `GROBID_URL` and raises `ParserUnavailable` when unconfigured, since the image is not dependable in this environment. | The spec allows an equivalent, and tests must not depend on a Java service. | GROBID-specific TEI defects surface only when the service is run. |
| R19 | Model gateway: provider-neutral OpenAI-compatible HTTP adapter; live calls require `SL_MODEL_API_KEY` and a registered model policy, and tests use a fake gateway. Tokenizers are registered with an explicit kind (`exact` or `heuristic`); a heuristic is never presented as the model's tokenizer. | No credentials belong in the repo, and §8 requires the tokenizer to be registered, not assumed. | Live-model behaviour is unverified until a key is supplied. |

Slice 2 note: R17-R19 supersede R6/R7 for their scope. Real model calls remain gated by `SL_MODEL_API_KEY`; PDF parsing is implemented via R18; live sources follow R17.
