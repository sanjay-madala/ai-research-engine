import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../api/client'
import {
  CLAIM_ID,
  CRITICISM_ID,
  PROJECT_ID,
  SPAN_OPPOSING_ID,
  SPAN_SUPPORTING_ID,
  jsonResponse,
  makeClaim,
  makeCriticism,
  makeSpan,
  stubFetch,
} from '../test/fixtures'
import { ClaimViewer } from './ClaimViewer'

function client() {
  return createApiClient({ baseUrl: 'http://api.test' })
}

function renderViewer() {
  render(<ClaimViewer api={client()} projectId={PROJECT_ID} claimId={CLAIM_ID} />)
}

describe('ClaimViewer', () => {
  it('shows the claim, both evidence sides, objections, decision, replies and version differences', async () => {
    const claim = makeClaim()
    const supporting = makeSpan()
    const opposing = makeSpan({
      id: SPAN_OPPOSING_ID,
      locator: 'page 3, reviewer comment',
      page: 3,
    })
    const objection = makeCriticism({
      current_status: 'unresolved',
      response_ids: ['99999999-9999-4999-8999-999999999991'],
    })
    stubFetch(() =>
      jsonResponse({
        claim,
        supporting: [supporting],
        opposing: [opposing],
        objections: [objection],
        official_decision: {
          decision: 'Reject',
          rationale: 'The baseline was not matched on sample size.',
          source: 'venue decision letter',
        },
        replies: [
          {
            id: '99999999-9999-4999-8999-999999999991',
            criticism_id: CRITICISM_ID,
            text: 'We re-ran the baseline with matched samples.',
            author: 'author',
          },
        ],
        version_differences: [
          {
            version_id: 'v-later',
            earlier_version_id: 'v-earlier',
            later_version_id: 'v-later',
            status: 'narrowed',
            explanation: 'Scope narrowed to the 2019 cohort.',
            field_differences: [
              { field: 'population', earlier: 'all cohorts', later: '2019 cohort', kind: 'changed' },
            ],
          },
        ],
      }),
    )
    renderViewer()

    const viewer = await screen.findByTestId('claim-viewer')
    expect(viewer.tagName).toBe('ARTICLE')
    expect(screen.getByTestId('claim-text')).toHaveTextContent(claim.text)

    expect(screen.getByTestId(`evidence-span-${SPAN_SUPPORTING_ID}`)).toHaveTextContent(
      supporting.locator,
    )
    expect(screen.getByTestId(`evidence-span-${SPAN_OPPOSING_ID}`)).toHaveTextContent(opposing.locator)

    const objectionRow = screen.getByTestId(`objection-row-${CRITICISM_ID}`)
    expect(within(objectionRow).getByTestId(`objection-status-${CRITICISM_ID}`)).toHaveTextContent(
      'Unresolved',
    )
    expect(within(objectionRow).getByText('BASE')).toBeInTheDocument()
    expect(within(objectionRow).getByText('STAT')).toBeInTheDocument()
    expect(screen.getAllByRole('columnheader').map((header) => header.textContent)).toEqual([
      'Taxonomy',
      'Severity',
      'Status',
      'Source note',
      'Reply',
    ])

    const decision = screen.getByTestId('official-decision')
    expect(decision).toHaveTextContent('Reject')
    expect(decision).toHaveTextContent('The baseline was not matched on sample size.')
    expect(decision).toHaveTextContent('venue decision letter')

    expect(screen.getByTestId(`reply-${CRITICISM_ID}`)).toHaveTextContent(
      'We re-ran the baseline with matched samples.',
    )

    const versionDiff = screen.getByTestId('version-diff-v-later')
    expect(versionDiff).toHaveTextContent('Narrowed')
    expect(versionDiff).toHaveTextContent('Scope narrowed to the 2019 cohort.')
    expect(versionDiff).toHaveTextContent('population')
    expect(versionDiff).toHaveTextContent('2019 cohort')
  })

  it('falls back to response ids when no reply text is sent', async () => {
    stubFetch(() =>
      jsonResponse({
        claim: makeClaim(),
        supporting: [],
        opposing: [],
        objections: [
          makeCriticism({ response_ids: ['99999999-9999-4999-8999-999999999991'] }),
        ],
      }),
    )
    renderViewer()

    expect(await screen.findByTestId(`reply-${CRITICISM_ID}`)).toHaveTextContent(
      '99999999-9999-4999-8999-999999999991',
    )
  })

  it('shows no_evidence when the claim has no evidence and no objections', async () => {
    stubFetch(() =>
      jsonResponse({ claim: makeClaim(), supporting: [], opposing: [], objections: [] }),
    )
    renderViewer()

    expect(await screen.findByTestId('empty-state-no_evidence')).toBeInTheDocument()
  })

  it('shows unfinished_search instead of no_evidence while the search is open', async () => {
    stubFetch(() =>
      jsonResponse({
        claim: makeClaim(),
        supporting: [],
        opposing: [],
        objections: [],
        search_complete: false,
      }),
    )
    renderViewer()

    expect(await screen.findByTestId('empty-state-unfinished_search')).toBeInTheDocument()
    expect(screen.queryByTestId('empty-state-no_evidence')).not.toBeInTheDocument()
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
    renderViewer()

    expect(await screen.findByTestId('empty-state-no_access')).toBeInTheDocument()
  })

  it('shows the official decision section even when the API omits it', async () => {
    stubFetch(() =>
      jsonResponse({ claim: makeClaim(), supporting: [], opposing: [], objections: [] }),
    )
    renderViewer()

    expect(await screen.findByTestId('official-decision')).toHaveTextContent(/not reported/i)
  })
})
