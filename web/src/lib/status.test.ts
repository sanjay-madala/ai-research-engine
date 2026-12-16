import { describe, expect, it } from 'vitest'
import { makeCandidate } from '../test/fixtures'
import {
  abstentionReason,
  candidateBand,
  candidateStatus,
  deriveScoreBand,
  formatScore,
  objectionStatus,
  strategyLabel,
} from './status'

describe('score bands', () => {
  it('uses the spec boundaries: 75 panel review, 55 more evidence, below archive', () => {
    expect(deriveScoreBand(100)).toBe('panel_review')
    expect(deriveScoreBand(75)).toBe('panel_review')
    expect(deriveScoreBand(74.9)).toBe('more_evidence')
    expect(deriveScoreBand(55)).toBe('more_evidence')
    expect(deriveScoreBand(54.9)).toBe('archive')
    expect(deriveScoreBand(0)).toBe('archive')
    expect(deriveScoreBand(null)).toBeNull()
  })

  it('prefers a band supplied by the API over the derived one', () => {
    expect(candidateBand(makeCandidate({ score: 90, band: 'archive' }))).toBe('archive')
    expect(candidateBand(makeCandidate({ score: 60, band: null }))).toBe('more_evidence')
  })

  it('formats scores to one decimal and shows a dash when unscored', () => {
    expect(formatScore(78.5)).toBe('78.5')
    expect(formatScore(75)).toBe('75.0')
    expect(formatScore(null)).toBe('–')
  })
})

describe('candidate status', () => {
  it('labels and tones every status distinctly', () => {
    expect(candidateStatus('shortlisted')).toMatchObject({ label: 'Shortlisted', tone: 'positive' })
    expect(candidateStatus('unsupported')).toMatchObject({ label: 'Unsupported', tone: 'negative' })
    expect(candidateStatus('deferred').tone).toBe('caution')
  })

  it('names the strategy in readable words', () => {
    expect(strategyLabel('complementary_weaknesses')).toBe('Complementary weaknesses')
    expect(strategyLabel('changed_feasibility')).toBe('Changed feasibility')
  })
})

describe('abstention reason', () => {
  it('shows an explicit reason from the payload', () => {
    expect(abstentionReason(makeCandidate({ abstain_reason: 'No permission for the dataset' }))).toBe(
      'No permission for the dataset',
    )
  })

  it('falls back to the abstaining status label when no reason is sent', () => {
    expect(abstentionReason(makeCandidate({ status: 'infeasible', abstain_reason: null }))).toBe(
      'Infeasible',
    )
    expect(abstentionReason(makeCandidate({ status: 'duplicate' }))).toBe('Duplicate')
  })

  it('reports None for a candidate that is still in play', () => {
    expect(abstentionReason(makeCandidate({ status: 'shortlisted' }))).toBe('None')
  })
})

describe('objection status', () => {
  it('maps every objection state to a label and tone', () => {
    expect(objectionStatus('addressed')).toEqual({ label: 'Addressed', tone: 'positive' })
    expect(objectionStatus('unresolved')).toEqual({ label: 'Unresolved', tone: 'caution' })
    expect(objectionStatus('disputed')).toEqual({ label: 'Disputed', tone: 'negative' })
    expect(objectionStatus('extracted')).toEqual({ label: 'Extracted', tone: 'neutral' })
  })
})
