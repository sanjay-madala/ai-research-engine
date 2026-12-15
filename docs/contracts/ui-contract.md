# UI contract, slice 1

Orchestrator-owned. The UI implementer must not edit this file. Verification:
`cd web && npm run typecheck && npm test -- --run && npm run build`.

## Routes

| Route | Screen | Data source |
|---|---|---|
| `/` | Redirects to `/candidates` | – |
| `/candidates` | Ranked candidate list | `GET /v1/projects/:projectId/candidates` |
| `/candidates/:candidateId/brief` | One-page decision brief | candidate from the list payload (no new endpoint) |
| `/claims/:claimId` | Claim and evidence viewer | `GET /v1/projects/:projectId/claims/:claimId/evidence` |

## Decision brief (spec §13)

Must show, each with a test id: question, strongest objection, changed
condition, nearest prior work, proposed experiment, disproof criterion,
estimated hours, spend ceiling, confidence limits and source links.

## Empty states

Distinguish exactly four reasons, never a generic message: `no_evidence`,
`no_access`, `unfinished_search`, `no_viable_proposal`.

## API client

`web/src/api/` holds hand-written TypeScript types mirroring this contract and
a fetch wrapper. Tests mock `fetch`; no network in tests, no MSW dependency.

## Visual rules

- No hex colours in components; design tokens only (`web/src/styles/tokens.css`).
- Status tones come from one shared module (`web/src/lib/status.ts`), never re-derived per screen.
- Accessible labels on every interactive element; tables use real `<table>` semantics.
- No `window.confirm|alert|prompt`; use inline confirmation states.
