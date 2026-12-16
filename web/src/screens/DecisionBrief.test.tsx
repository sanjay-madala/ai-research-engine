import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import type { CandidateBrief } from '../api/types'
import { createApiClient } from '../api/client'
import {
  CANDIDATE_ID,
  CLAIM_ID,
  PROJECT_ID,
  SNAPSHOT_ID,
  jsonResponse,
  makeCandidate,
  stubFetch,
} from '../test/fixtures'
import { DecisionBrief } from './DecisionBrief'

function client() {
  return createApiClient({ baseUrl: 'http://api.test' })
}

function listResponse(items: ReturnType<typeof makeCandidate>[]) {
  return { items, next_cursor: null, snapshot_id: SNAPSHOT_ID }
}

const FULL_BRIEF: CandidateBrief = {
  question: 'Does the recalibration explain the forecast gain?',
  strongest_objection: 'The cohort was selected after the recalibration.',
  changed_condition: 'Sensor recalibrated in 2019.',
  nearest_prior_work: ['Source Identity in Summaries (2021)', 'Calibration Drift (2023)'],
  proposed_experiment: 'Re-run the forecast with fixed seeds on the original mapping.',
  disproof_criterion: 'The gain disappears with the original sensor mapping.',
  estimated_hours: 12,
  spend_ceiling_usd: 40,
  source_links: ['https://example.org/paper', `/claims/${CLAIM_ID}`],
}

function renderBrief() {
  render(<DecisionBrief api={client()} projectId={PROJECT_ID} candidateId={CANDIDATE_ID} />)
}

describe('DecisionBrief', () => {
  it('shows every required brief field from the candidate payload', async () => {
    stubFetch(() =>
      jsonResponse(
        listResponse([
          makeCandidate({ brief: FULL_BRIEF, confidence_low: 72.5, confidence_high: 83.75 }),
        ]),
      ),
    )
    renderBrief()

    const brief = await screen.findByTestId('decision-brief')
    expect(brief.tagName).toBe('ARTICLE')

    expect(screen.getByTestId('brief-question')).toHaveTextContent(FULL_BRIEF.question)
    expect(screen.getByTestId('brief-objection')).toHaveTextContent(FULL_BRIEF.strongest_objection)
    expect(screen.getByTestId('brief-changed-condition')).toHaveTextContent(
      FULL_BRIEF.changed_condition,
    )
    const priorWork = screen.getByTestId('brief-prior-work')
    expect(within(priorWork).getByText('Source Identity in Summaries (2021)')).toBeInTheDocument()
    expect(within(priorWork).getByText('Calibration Drift (2023)')).toBeInTheDocument()
    expect(screen.getByTestId('brief-experiment')).toHaveTextContent(FULL_BRIEF.proposed_experiment)
    expect(screen.getByTestId('brief-disproof')).toHaveTextContent(FULL_BRIEF.disproof_criterion)
    expect(screen.getByTestId('brief-hours')).toHaveTextContent('12')
    expect(screen.getByTestId('brief-spend')).toHaveTextContent('$40.00')
    expect(screen.getByTestId('brief-confidence')).toHaveTextContent('[72.5, 83.75]')

    expect(screen.getByTestId('brief-source-link-0')).toHaveAttribute(
      'href',
      'https://example.org/paper',
    )
    expect(screen.getByTestId('brief-source-link-1')).toHaveAttribute(
      'href',
      `/claims/${CLAIM_ID}`,
    )
  })

  it('falls back to the core candidate fields when the brief payload is absent', async () => {
    const candidate = makeCandidate()
    stubFetch(() => jsonResponse(listResponse([candidate])))
    renderBrief()

    await screen.findByTestId('decision-brief')
    expect(screen.getByTestId('brief-question')).toHaveTextContent(candidate.proposed_change)
    expect(screen.getByTestId('brief-objection')).toHaveTextContent(candidate.counterargument)
    expect(screen.getByTestId('brief-changed-condition')).toHaveTextContent(
      candidate.proposed_change,
    )
    expect(screen.getByTestId('brief-prior-work')).toHaveTextContent(
      candidate.nearest_work_ids[0],
    )
    expect(screen.getByTestId('brief-experiment')).toHaveTextContent(candidate.prediction)
    expect(screen.getByTestId('brief-experiment')).toHaveTextContent(candidate.primary_metric)
    expect(screen.getByTestId('brief-disproof')).toHaveTextContent(candidate.failure_condition)
    expect(screen.getByTestId('brief-hours')).toHaveTextContent('Pending protocol draft')
    expect(screen.getByTestId('brief-spend')).toHaveTextContent('Pending protocol draft')
    expect(screen.getByTestId('brief-confidence')).toHaveTextContent('Not estimated')
    expect(screen.getByTestId('brief-source-link-0')).toHaveAttribute('href', `/claims/${CLAIM_ID}`)
  })

  it('never invents a confidence limit when only one bound is present', async () => {
    stubFetch(() =>
      jsonResponse(
        listResponse([makeCandidate({ confidence_low: 72.5, confidence_high: null })]),
      ),
    )
    renderBrief()

    await screen.findByTestId('decision-brief')
    expect(screen.getByTestId('brief-confidence')).toHaveTextContent('Not estimated')
  })

  it('explains when the candidate id is not in the list payload', async () => {
    stubFetch(() => jsonResponse(listResponse([])))
    renderBrief()

    expect(await screen.findByRole('heading', { name: /candidate not found/i })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: /back to candidates/i })).toHaveAttribute(
      'href',
      '/candidates',
    )
  })

  it('shows the no_access empty state on 403', async () => {
    stubFetch(() =>
      jsonResponse(
        {
          code: 'forbidden',
          message: 'actor lacks permission',
          field: null,
          retryable: false,
          trace_id: null,
        },
        { status: 403 },
      ),
    )
    renderBrief()

    expect(await screen.findByTestId('empty-state-no_access')).toBeInTheDocument()
  })
})
