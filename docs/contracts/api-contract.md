# API contract, slice 1

Versioned JSON under `/v1/projects/{project_id}` (spec §15). Orchestrator-owned.
Implementers add route modules under `backend/app/api/routes/` and report the
one-line registration; only the orchestrator edits `app/api/router.py`.

## Common rules

- Auth: `X-Actor` (non-empty) and `X-Role` (one of the roles in `app/domain/types.py`) headers. Missing or invalid → 403 `forbidden`.
- Every mutation requires `Idempotency-Key` header. Replay returns the stored response with no duplicate side effects.
- Every update requires `If-Match-Revision: <int>`. Mismatch → 409 `revision_conflict`.
- Errors use the `ErrorEnvelope` shape from `app/domain/types.py`:
  `{"code": "...", "message": "...", "field": null, "retryable": false, "trace_id": "..."}`.
- Status codes: 403 denied, 409 revision/budget/state conflict, 422 invalid scientific input, 429 throttled.
- List endpoints use cursor pagination (`?cursor=&limit=`) and return `{"items": [...], "next_cursor": "..."}`.
- Sealed outcomes never leak through error details.

## Slice endpoints (in scope)

| Method and path | Owner | Input (body) | Response |
|---|---|---|---|
| POST `/imports` | B | `{"source", "revision", "manifest_digest", "policy"}` | 202 `{"job_id", "status", "status_url", "reserved_usd", "reconciliation": {...}}` |
| POST `/snapshots` | A | `{"mode", "cutoff", "filters", "rights_version"}` | 201 `{"snapshot_id", "manifest_digest", "sealed_at", "coverage": {...}}` |
| GET `/audit/{entity_id}` | A | – | `{"events": [AuditEvent...]}` |
| GET `/works/{work_id}/timeline` | C | – | `{"work_id", "versions": [...], "claim_differences": [...]}` |
| GET `/claims/{claim_id}/evidence` | C | – | `{"claim": Claim, "supporting": [EvidenceSpan], "opposing": [EvidenceSpan], "objections": [Criticism], "official_decision": str \| null, "replies": [Criticism], "version_differences": [VersionDifference]}` |
| POST `/relations/{relation_id}/adjudications` | C | `{"verdict", "reason", "evidence_ids"}` | `{"relation": Relation, "stale_dependants": [...]}` |
| POST `/discovery-runs` | D | `{"snapshot_id", "mode", "arm", "strategies", "model_policy", "limit", "max_cost_usd", "allow_live_search", "seed"}` | 202 `{"job_id", "status_url", "token_forecast", "reserved_usd"}` |
| GET `/candidates` | D | query `status, strategy, min_score, cursor, limit` | `{"items": [Candidate...], "next_cursor", "snapshot_id"}` |
| POST `/candidates/{candidate_id}/dispositions` | D | `{"decision", "reason", "comparison_ids"}` | `{"candidate": Candidate, "routed_to": "..."}` |
| POST `/protocols` | D | protocol draft fields (spec §10.1) | 201 `{"protocol": Protocol, "validation_issues": [...]}` or 422 |
| POST `/protocols/{protocol_id}/register` | D | `{"approval_digest", "authorized_ceiling_usd"}` | `{"protocol": Protocol, "registered_at"}` |

## Deferred (documented, not stubbed)

`POST /runs`, `POST /runs/{id}/cancel`, `POST /findings/{id}/reviews`,
`POST /evaluations/{id}/lock`, `POST /exports` — execution and evaluation are
spec days 41–90 and are out of slice 1.

## Behavioural requirements

- A live-search request against a replay snapshot is rejected (422 `live_search_in_replay`) even if `allow_live_search` is true.
- A registered protocol is immutable: a second register call is 409 `already_registered` unless the payload digest matches (idempotent replay).
- Candidate dispositions are one of the `CandidateStatus` values and record a reason.
- `POST /snapshots` in `historical_replay` mode requires a cutoff; the manifest digest covers permitted record IDs and their hashes.
- Candidates carry `band`, `abstain_reason` and `confidence_low`/`confidence_high` (the score range for disputed factors). The brief renders estimated hours and spend ceiling as "pending protocol draft" when no protocol exists; never invent those numbers.
- `official_decision` is the venue decision string for the claim's version, `replies` are author responses linked to the claim's objections, and `version_differences` carry the claim-level classification per related version (spec §6.2).

## Analysis workspace (slice A1)

Reads exported analysis artefacts from `SL_ANALYSIS_DIR` (default `../scratch/analysis-all`, containing `report.json` and `dossier-<rank>-<forum>.md` files). Read-only except the QA ledger reservation.

| Method and path | Input | Response |
|---|---|---|
| GET `/analysis/report` | – | `{"report": <report.json content>}` |
| GET `/analysis/dossiers` | query `query, year, code, cursor, limit=50` | `{"items": [{"rank", "forum", "title", "year", "weight", "codes": ["BASE", ...], "snippet"}], "next_cursor": str \| null, "facets": {"years": {"2025": 136}, "codes": {"BASE": 812}}} ` |
| GET `/analysis/dossiers/{rank}` | – | `{"rank", "forum", "markdown"}` or 404 `not_found` |
| POST `/analysis/qa` | `{"question", "max_context_items": 8, "max_cost_usd"}` | `{"status": "answered" \| "evidence_only", "answer": str \| null, "reason": str \| null, "evidence": [{"rank", "forum", "title", "excerpt"}], "usage": {"input_tokens", "output_tokens", "cost_usd"} \| null}` |

Behaviour:
- Search is case-insensitive token matching over the dossier title and body; `year` and `code` are exact filters; results are ordered by rank ascending; pagination uses the rank as the cursor.
- QA selects at most `max_context_items` dossiers by search score, packs them with the workspace packer (`app/workspace/packing.py`), and:
  - with `SL_MODEL_API_KEY` set: reserves `max_cost_usd` through the ledger, calls the model gateway, settles actual usage, returns `status="answered"` with an answer whose cited dossier references are verified against the evidence (`verify_references`);
  - without a key: returns `status="evidence_only"`, `reason="model_gateway_unavailable"`, the packed evidence and no usage. Never fabricate an answer.
- A missing or empty question is 422 `invalid_question`; exceeding the ledger ceiling is 409 `budget_conflict`.
