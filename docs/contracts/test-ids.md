# Test-id contract, slice 1

Orchestrator-owned. Every id below must exist when its feature is enabled;
adding ids mid-build is a contract change.

## Candidates list

- `candidates-list`
- `candidate-row-{candidateId}`
- `candidate-score-{candidateId}`
- `candidate-band-{candidateId}`
- `candidate-strategy-{candidateId}`
- `candidate-status-{candidateId}`
- `candidate-abstain-reason-{candidateId}`

## Decision brief

- `decision-brief`
- `brief-question`
- `brief-objection`
- `brief-changed-condition`
- `brief-prior-work`
- `brief-experiment`
- `brief-disproof`
- `brief-hours`
- `brief-spend`
- `brief-confidence`
- `brief-source-link-{n}`

## Claim viewer

- `claim-viewer`
- `claim-text`
- `evidence-span-{spanId}`
- `objection-row-{criticismId}`
- `objection-status-{criticismId}`
- `official-decision`
- `reply-{criticismId}`
- `version-diff-{versionId}`

## Empty states

- `empty-state-no_evidence`
- `empty-state-no_access`
- `empty-state-unfinished_search`
- `empty-state-no_viable_proposal`

## Analysis workspace

- `analysis-explorer`
- `analysis-search-input`
- `analysis-year-filter`
- `analysis-code-filter`
- `analysis-result-row-{rank}`
- `analysis-dossier-viewer`
- `qa-panel`
- `qa-question-input`
- `qa-submit`
- `qa-answer`
- `qa-evidence-{rank}`
- `qa-status-evidence_only`
