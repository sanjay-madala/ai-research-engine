import { describe, expect, it } from 'vitest'
import {
  bandStatus,
  candidateStatus,
  formatScore,
  objectionStatus,
  strategyLabel,
  versionDiffStatus,
} from './status'

describe('score display', () => {
  it('formats scores to one decimal and shows a dash when unscored', () => {
    expect(formatScore(78.5)).toBe('78.5')
    expect(formatScore(75)).toBe('75.0')
    expect(formatScore(null)).toBe('–')
  })

  it('labels the band exactly as the API reports it', () => {
    expect(bandStatus('panel_review')).toEqual({ label: 'Panel review', tone: 'positive' })
    expect(bandStatus('more_evidence')).toEqual({ label: 'More evidence', tone: 'caution' })
    expect(bandStatus('archive')).toEqual({ label: 'Archive', tone: 'neutral' })
    expect(bandStatus(null)).toBeNull()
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

describe('objection status', () => {
  it('maps every objection state to a label and tone', () => {
    expect(objectionStatus('addressed')).toEqual({ label: 'Addressed', tone: 'positive' })
    expect(objectionStatus('unresolved')).toEqual({ label: 'Unresolved', tone: 'caution' })
    expect(objectionStatus('disputed')).toEqual({ label: 'Disputed', tone: 'negative' })
    expect(objectionStatus('extracted')).toEqual({ label: 'Extracted', tone: 'neutral' })
  })
})

describe('version differences', () => {
  it('labels every claim-level version status', () => {
    expect(versionDiffStatus('retained')).toEqual({ label: 'Retained', tone: 'positive' })
    expect(versionDiffStatus('narrowed')).toEqual({ label: 'Narrowed', tone: 'caution' })
    expect(versionDiffStatus('contradicted')).toEqual({
      label: 'Contradicted',
      tone: 'negative',
    })
    expect(versionDiffStatus('absent')).toEqual({ label: 'Absent', tone: 'neutral' })
  })
})
