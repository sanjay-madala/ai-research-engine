/**
 * Hand-written types mirroring the SecondLook API contract
 * (docs/contracts/api-contract.md and backend/app/domain/types.py).
 *
 * Field names stay snake_case because the backend serialises Pydantic models
 * with `model_dump(mode="json")`.
 *
 * Optional fields marked "UI extension" are additive presentation data the API
 * may include (see backend/app/discovery/brief.py and the lineage reports).
 * Screens render them when present and fall back to the core record fields
 * when they are absent; nothing is invented client-side.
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
  confidence_limits: [number, number] | null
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
  status: CandidateStatus
  /** UI extension: band computed by the ranking pipeline. */
  band?: ScoreBand | null
  /** UI extension: explicit reason when the candidate abstains. */
  abstain_reason?: string | null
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

/** UI extension: the venue's official decision on the claim's source. */
export interface OfficialDecision {
  decision: string
  rationale?: string | null
  source?: string | null
}

/** UI extension: an author/curator reply to an objection. */
export interface CriticismReply {
  id: Uuid
  criticism_id: Uuid
  text: string
  author?: string | null
  created_at?: IsoTimestamp | null
}

/** UI extension: a field-level difference between two claim versions. */
export interface FieldDifference {
  field: string
  earlier: string | null
  later: string | null
  kind: 'added' | 'removed' | 'changed'
}

/** UI extension: one version-to-version claim difference report. */
export interface VersionDifference {
  version_id: Uuid
  earlier_version_id?: Uuid | null
  later_version_id?: Uuid | null
  status: string
  explanation: string
  similarity?: number | null
  remains_open?: boolean
  field_differences?: FieldDifference[]
}

export interface ClaimEvidenceResponse {
  claim: Claim
  supporting: EvidenceSpan[]
  opposing: EvidenceSpan[]
  objections: Criticism[]
  /** UI extension: official venue decision and rationale. */
  official_decision?: OfficialDecision | null
  /** UI extension: replies to objections. */
  replies?: CriticismReply[]
  /** UI extension: version-to-version differences for this claim. */
  version_differences?: VersionDifference[]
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
