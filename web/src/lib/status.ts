/**
 * Single source of truth for status labels and tones.
 *
 * Every screen reads from here; nothing re-derives a label or a colour tone
 * locally (docs/contracts/ui-contract.md, "Visual rules").
 */
import type {
  Candidate,
  CandidateStatus,
  ObjectionState,
  ScoreBand,
  StrategyName,
} from '../api/types'

export type Tone = 'positive' | 'caution' | 'negative' | 'neutral' | 'info'

export interface StatusMeta {
  label: string
  tone: Tone
}

/** Spec §7.4 default bands: 75-100 panel review, 55-<75 more evidence, <55 archive. */
export const PANEL_REVIEW_MIN = 75
export const MORE_EVIDENCE_MIN = 55

export const CANDIDATE_STATUS_META: Record<CandidateStatus, StatusMeta> = {
  draft: { label: 'Draft', tone: 'neutral' },
  screened: { label: 'Screened', tone: 'info' },
  shortlisted: { label: 'Shortlisted', tone: 'positive' },
  duplicate: { label: 'Duplicate', tone: 'caution' },
  already_addressed: { label: 'Already addressed', tone: 'negative' },
  infeasible: { label: 'Infeasible', tone: 'negative' },
  unsupported: { label: 'Unsupported', tone: 'negative' },
  deferred: { label: 'Deferred', tone: 'caution' },
  protocol_ready: { label: 'Protocol ready', tone: 'positive' },
}

const ABSTENTION_STATUSES: ReadonlySet<CandidateStatus> = new Set([
  'duplicate',
  'already_addressed',
  'infeasible',
  'unsupported',
  'deferred',
])

export const OBJECTION_STATUS_META: Record<ObjectionState, StatusMeta> = {
  extracted: { label: 'Extracted', tone: 'neutral' },
  checked: { label: 'Checked', tone: 'info' },
  unresolved: { label: 'Unresolved', tone: 'caution' },
  adjudicated: { label: 'Adjudicated', tone: 'info' },
  partly_addressed: { label: 'Partly addressed', tone: 'info' },
  addressed: { label: 'Addressed', tone: 'positive' },
  disputed: { label: 'Disputed', tone: 'negative' },
  unassessable: { label: 'Unassessable', tone: 'caution' },
}

export const SCORE_BAND_META: Record<ScoreBand, StatusMeta> = {
  panel_review: { label: 'Panel review', tone: 'positive' },
  more_evidence: { label: 'More evidence', tone: 'caution' },
  archive: { label: 'Archive', tone: 'neutral' },
}

export function deriveScoreBand(score: number | null): ScoreBand | null {
  if (score === null || !Number.isFinite(score)) return null
  if (score >= PANEL_REVIEW_MIN) return 'panel_review'
  if (score >= MORE_EVIDENCE_MIN) return 'more_evidence'
  return 'archive'
}

export function candidateBand(candidate: Candidate): ScoreBand | null {
  return candidate.band ?? deriveScoreBand(candidate.score)
}

export function formatScore(score: number | null): string {
  return score === null || !Number.isFinite(score) ? '–' : score.toFixed(1)
}

export function candidateStatus(status: CandidateStatus): StatusMeta {
  return CANDIDATE_STATUS_META[status]
}

export function objectionStatus(status: ObjectionState): StatusMeta {
  return OBJECTION_STATUS_META[status]
}

export function bandStatus(band: ScoreBand | null): StatusMeta | null {
  return band === null ? null : SCORE_BAND_META[band]
}

const VERSION_DIFF_STATUS_META: Record<string, StatusMeta> = {
  retained: { label: 'Retained', tone: 'positive' },
  narrowed: { label: 'Narrowed', tone: 'caution' },
  extended: { label: 'Extended', tone: 'info' },
  corrected: { label: 'Corrected', tone: 'caution' },
  contradicted: { label: 'Contradicted', tone: 'negative' },
  absent: { label: 'Absent', tone: 'neutral' },
  uncertain: { label: 'Uncertain', tone: 'caution' },
}

function humanize(value: string): string {
  const words = value.split('_').join(' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export function versionDiffStatus(status: string): StatusMeta {
  return VERSION_DIFF_STATUS_META[status] ?? { label: humanize(status), tone: 'neutral' }
}

export function strategyLabel(strategy: StrategyName): string {
  return humanize(strategy)
}

/**
 * The reason a candidate is not in play. Uses the explicit reason when the API
 * sends one, otherwise the label of an abstaining status, otherwise "None".
 */
export function abstentionReason(candidate: Candidate): string {
  const explicit = candidate.abstain_reason?.trim()
  if (explicit) return explicit
  if (ABSTENTION_STATUSES.has(candidate.status)) {
    return CANDIDATE_STATUS_META[candidate.status].label
  }
  return 'None'
}
