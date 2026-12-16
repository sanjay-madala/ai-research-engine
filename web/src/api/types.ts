/**
 * Hand-written types mirroring the SecondLook API contract
 * (docs/contracts/api-contract.md and backend/app/domain/types.py).
 *
 * Field names stay snake_case because the backend serialises Pydantic models
 * with `model_dump(mode="json")`.
 *
 * Optional fields marked "UI extension" are additive presentation data that
 * is not guaranteed by the contract yet (the assembled decision brief and the
 * search-completeness flag). Screens render them when present and fall back to
 * the core record fields when they are absent; nothing is invented client-side.
 * Everything else is guaranteed by the R12 amendment (docs/contracts/decisions.md).
 */

export type Uuid = string
export type IsoTimestamp = string

export interface Provenance {
  source: string
  source_version: string | null
  retrieved_at: IsoTimestamp | null
  extractor: string | null
  confidence: number | null
}

export interface RecordEnvelope {
  id: Uuid
  project_id: Uuid
  revision: number
  created_at: IsoTimestamp
  updated_at: IsoTimestamp
  actor: string
  provenance: Provenance
}

export const OBJECTION_CODES = [
  'BASE',
  'ABL',
  'STAT',
  'SCALE',
  'GEN',
  'THEORY',
  'COST',
  'NOV',
  'COMM',
  'DATA',
  'INTEGRITY',
  'OTHER',
] as const

export type ObjectionCode = (typeof OBJECTION_CODES)[number]

export type ObjectionState =
  | 'extracted'
  | 'checked'
  | 'unresolved'
  | 'adjudicated'
  | 'partly_addressed'
  | 'addressed'
  | 'disputed'
  | 'unassessable'

export type CandidateStatus =
  | 'draft'
  | 'screened'
  | 'shortlisted'
  | 'duplicate'
  | 'already_addressed'
  | 'infeasible'
  | 'unsupported'
  | 'deferred'
  | 'protocol_ready'

export type StrategyName =
  | 'changed_feasibility'
  | 'complementary_weaknesses'
  | 'domain_transfer'
  | 'scale_dependence'
  | 'theoretical_bridge'
  | 'unexpected_negative_result'
  | 'disagreement_across_studies'

export type ScoreFactor =
  | 'importance'
  | 'evidence_quality'
  | 'enabling_change'
  | 'distinct_contribution'
  | 'discriminating_power'
  | 'feasibility'
  | 'reproducibility'

export type ScoreBand = 'panel_review' | 'more_evidence' | 'archive'

export type VersionClaimStatus =
  | 'retained'
  | 'narrowed'
  | 'extended'
  | 'corrected'
  | 'contradicted'
  | 'absent'
  | 'uncertain'

export type ClaimType =
  | 'observation'
  | 'conjecture'
  | 'mathematical_statement'
  | 'assumption'
  | 'proposed_method'

export type SpeakerType =
  | 'reviewer'
  | 'meta_review'
  | 'decision'
  | 'author'
  | 'curator'
  | 'engine'

/** One-page decision brief (spec §13, backend DecisionBrief). */
export interface CandidateBrief {
  question: string
  strongest_objection: string
  changed_condition: string
  nearest_prior_work: string[]
  proposed_experiment: string
  disproof_criterion: string
  estimated_hours: number
  spend_ceiling_usd: number
  source_links: string[]
  score_display?: string | null
}

export interface Candidate extends RecordEnvelope {
  snapshot_id: Uuid
  strategy: StrategyName
  source_claim_ids: Uuid[]
  objection_ids: Uuid[]
  proposed_change: string
  counterargument: string
  prediction: string
  failure_condition: string
  primary_metric: string
  nearest_work_ids: Uuid[]
  score_factors: Partial<Record<ScoreFactor, number | null>>
  score: number | null
  band: ScoreBand | null
  abstain_reason: string | null
  confidence_low: number | null
  confidence_high: number | null
  status: CandidateStatus
  /** UI extension: assembled decision brief for this candidate. */
  brief?: CandidateBrief | null
}

export interface CandidateListResponse {
  items: Candidate[]
  next_cursor: string | null
  snapshot_id: Uuid | null
}

export interface CandidateQuery {
  status?: CandidateStatus
  strategy?: StrategyName
  min_score?: number
  snapshot_id?: Uuid
  cursor?: string | null
  limit?: number
}

export interface Claim extends RecordEnvelope {
  version_id: Uuid
  claim_type: ClaimType
  text: string
  population: string | null
  intervention: string | null
  comparator: string | null
  outcome: string | null
  conditions: string | null
  uncertainty: string | null
  evidence_ids: Uuid[]
}

export interface EvidenceSpan extends RecordEnvelope {
  version_id: Uuid
  locator: string
  artifact_digest: string
  page: number | null
  start_offset: number | null
  end_offset: number | null
  text_digest: string
  extractor: string
  confidence: number | null
}

export interface Criticism extends RecordEnvelope {
  source_note: string
  speaker_type: SpeakerType
  claim_ids: Uuid[]
  taxonomy: ObjectionCode[]
  severity: number
  agreement: number
  confidence: number
  response_ids: Uuid[]
  current_status: ObjectionState
  evidence_ids: Uuid[]
}

/** Claim-level difference between two versions of a work (spec §6.2). */
export interface VersionDifference {
  version_id: Uuid
  status: VersionClaimStatus
  summary: string
}

export interface ClaimEvidenceResponse {
  claim: Claim
  supporting: EvidenceSpan[]
  opposing: EvidenceSpan[]
  objections: Criticism[]
  official_decision: string | null
  replies: Criticism[]
  version_differences: VersionDifference[]
  /** UI extension: false while discovery has not finished for the snapshot. */
  search_complete?: boolean
}

/** ErrorEnvelope from backend/app/domain/types.py. */
export interface ApiErrorEnvelope {
  code: string
  message: string
  field: string | null
  retryable: boolean
  trace_id: string | null
}
