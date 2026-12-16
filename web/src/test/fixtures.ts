import { vi } from 'vitest'
import type {
  Candidate,
  Claim,
  ClaimEvidenceResponse,
  Criticism,
  EvidenceSpan,
  Provenance,
  VersionDifference,
} from '../api/types'

export const PROJECT_ID = '11111111-1111-4111-8111-111111111111'
export const SNAPSHOT_ID = '22222222-2222-4222-8222-222222222222'
export const CLAIM_ID = '33333333-3333-4333-8333-333333333331'
export const CANDIDATE_ID = '44444444-4444-4444-8444-444444444441'
export const SPAN_SUPPORTING_ID = '55555555-5555-4555-8555-555555555551'
export const SPAN_OPPOSING_ID = '55555555-5555-4555-8555-555555555552'
export const CRITICISM_ID = '66666666-6666-4666-8666-666666666661'
export const REPLY_ID = '99999999-9999-4999-8999-999999999991'

export function makeProvenance(overrides: Partial<Provenance> = {}): Provenance {
  return {
    source: 'test-fixture',
    source_version: null,
    retrieved_at: null,
    extractor: null,
    confidence: null,
    ...overrides,
  }
}

export function makeCandidate(overrides: Partial<Candidate> = {}): Candidate {
  return {
    id: CANDIDATE_ID,
    project_id: PROJECT_ID,
    revision: 1,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    actor: 'curator@example.org',
    provenance: makeProvenance(),
    snapshot_id: SNAPSHOT_ID,
    strategy: 'changed_feasibility',
    source_claim_ids: [CLAIM_ID],
    objection_ids: [CRITICISM_ID],
    proposed_change: 'Re-run the forecast on the 2019 cohort after the sensor recalibration.',
    counterargument: 'The reported effect may be an artefact of the recalibration, not the model.',
    prediction: 'Forecast error drops by at least 10% on the recalibrated cohort.',
    failure_condition: 'Error drops by less than 3% or reverses sign.',
    primary_metric: 'mean absolute error',
    nearest_work_ids: ['77777777-7777-4777-8777-777777777771'],
    score_factors: { importance: 4, evidence_quality: 3 },
    score: 78.5,
    band: 'panel_review',
    abstain_reason: null,
    confidence_low: null,
    confidence_high: null,
    status: 'shortlisted',
    ...overrides,
  }
}

export function makeClaim(overrides: Partial<Claim> = {}): Claim {
  return {
    id: CLAIM_ID,
    project_id: PROJECT_ID,
    revision: 1,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    actor: 'curator@example.org',
    provenance: makeProvenance(),
    version_id: '88888888-8888-4888-8888-888888888881',
    claim_type: 'observation',
    text: 'The forecast remains calibrated after the sensor recalibration.',
    population: '2019 cohort',
    intervention: null,
    comparator: null,
    outcome: 'forecast error',
    conditions: null,
    uncertainty: null,
    evidence_ids: [SPAN_SUPPORTING_ID],
    ...overrides,
  }
}

export function makeSpan(overrides: Partial<EvidenceSpan> = {}): EvidenceSpan {
  return {
    id: SPAN_SUPPORTING_ID,
    project_id: PROJECT_ID,
    revision: 1,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    actor: 'curator@example.org',
    provenance: makeProvenance(),
    version_id: '88888888-8888-4888-8888-888888888881',
    locator: 'section 4.2, paragraph 3',
    artifact_digest: 'a'.repeat(64),
    page: 12,
    start_offset: 100,
    end_offset: 240,
    text_digest: 'b'.repeat(64),
    extractor: 'grobid',
    confidence: 0.91,
    ...overrides,
  }
}

export function makeCriticism(overrides: Partial<Criticism> = {}): Criticism {
  return {
    id: CRITICISM_ID,
    project_id: PROJECT_ID,
    revision: 1,
    created_at: '2026-12-01T00:00:00Z',
    updated_at: '2026-12-01T00:00:00Z',
    actor: 'reviewer@example.org',
    provenance: makeProvenance(),
    source_note: 'The baseline is not matched on sample size.',
    speaker_type: 'reviewer',
    claim_ids: [CLAIM_ID],
    taxonomy: ['BASE', 'STAT'],
    severity: 3,
    agreement: 2,
    confidence: 3,
    response_ids: [],
    current_status: 'unresolved',
    evidence_ids: [SPAN_OPPOSING_ID],
    ...overrides,
  }
}

export function makeReply(overrides: Partial<Criticism> = {}): Criticism {
  return makeCriticism({
    id: REPLY_ID,
    actor: 'author@example.org',
    speaker_type: 'author',
    source_note: 'We re-ran the baseline with matched samples.',
    taxonomy: ['STAT'],
    current_status: 'addressed',
    response_ids: [],
    evidence_ids: [],
    ...overrides,
  })
}

export function makeVersionDifference(
  overrides: Partial<VersionDifference> = {},
): VersionDifference {
  return {
    version_id: '88888888-8888-4888-8888-888888888882',
    status: 'narrowed',
    summary: 'Scope narrowed to the 2019 cohort.',
    ...overrides,
  }
}

export function makeEvidenceResponse(
  overrides: Partial<ClaimEvidenceResponse> = {},
): ClaimEvidenceResponse {
  return {
    claim: makeClaim(),
    supporting: [],
    opposing: [],
    objections: [],
    official_decision: null,
    replies: [],
    version_differences: [],
    ...overrides,
  }
}

export function jsonResponse(body: unknown, init: { status?: number } = {}): Response {
  return new Response(JSON.stringify(body), {
    status: init.status ?? 200,
    headers: { 'Content-Type': 'application/json' },
  })
}

export function textResponse(body: string, init: { status?: number } = {}): Response {
  return new Response(body, { status: init.status ?? 500 })
}

export function stubFetch(
  handler: (url: string, init?: RequestInit) => Response | Promise<Response>,
) {
  const mock = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
    Promise.resolve(handler(String(input), init)),
  )
  vi.stubGlobal('fetch', mock)
  return mock
}
