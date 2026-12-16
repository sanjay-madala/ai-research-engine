import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../api/client'
import {
  CLAIM_ID,
  CRITICISM_ID,
  PROJECT_ID,
  REPLY_ID,
  SPAN_OPPOSING_ID,
  SPAN_SUPPORTING_ID,
  jsonResponse,
  makeClaim,
  makeCriticism,
  makeEvidenceResponse,
  makeReply,
  makeSpan,
  makeVersionDifference,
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
    const objection = makeCriticism({ current_status: 'unresolved', response_ids: [REPLY_ID] })
    const reply = makeReply()
    const difference = makeVersionDifference()
    stubFetch(() =>
      jsonResponse(
        makeEvidenceResponse({
          claim,
          supporting: [supporting],
          opposing: [opposing],
          objections: [objection],
          official_decision: 'Reject',
          replies: [reply],
          version_differences: [difference],
        }),
      ),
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

    const replyCell = screen.getByTestId(`reply-${CRITICISM_ID}`)
    expect(replyCell).toHaveTextContent(reply.source_note)
    expect(within(replyCell).getByText('Addressed')).toBeInTheDocument()

    const versionDiff = screen.getByTestId(`version-diff-${difference.version_id}`)
    expect(versionDiff).toHaveTextContent('Narrowed')
    expect(versionDiff).toHaveTextContent(difference.summary)
  })

  it('says no decision is available when the venue decision is null', async () => {
    stubFetch(() => jsonResponse(makeEvidenceResponse()))
    renderViewer()

    expect(await screen.findByTestId('official-decision')).toHaveTextContent(
      /no decision available/i,
    )
  })

  it('renders one version difference per related version with its own status', async () => {
    const retained = makeVersionDifference({
      version_id: 'v-retained',
      status: 'retained',
      summary: 'Claim retained unchanged.',
    })
    const contradicted = makeVersionDifference({
      version_id: 'v-contradicted',
      status: 'contradicted',
      summary: 'Sample size changed from 40 to 400.',
    })
    stubFetch(() =>
      jsonResponse(makeEvidenceResponse({ version_differences: [retained, contradicted] })),
    )
    renderViewer()

    expect(await screen.findByTestId('version-diff-v-retained')).toHaveTextContent('Retained')
    const second = screen.getByTestId('version-diff-v-contradicted')
    expect(second).toHaveTextContent('Contradicted')
    expect(second).toHaveTextContent('Sample size changed from 40 to 400.')
  })

  it('falls back to response ids when no author reply is linked', async () => {
    stubFetch(() =>
      jsonResponse(
        makeEvidenceResponse({
          objections: [makeCriticism({ response_ids: [REPLY_ID] })],
        }),
      ),
    )
    renderViewer()

    expect(await screen.findByTestId(`reply-${CRITICISM_ID}`)).toHaveTextContent(REPLY_ID)
  })

  it('shows no_evidence when the claim has no evidence and no objections', async () => {
    stubFetch(() => jsonResponse(makeEvidenceResponse()))
    renderViewer()

    expect(await screen.findByTestId('empty-state-no_evidence')).toBeInTheDocument()
  })

  it('shows unfinished_search instead of no_evidence while the search is open', async () => {
    stubFetch(() => jsonResponse(makeEvidenceResponse({ search_complete: false })))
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
})
