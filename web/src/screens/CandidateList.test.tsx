import { fireEvent, render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../api/client'
import {
  CANDIDATE_ID,
  PROJECT_ID,
  SNAPSHOT_ID,
  jsonResponse,
  makeCandidate,
  stubFetch,
} from '../test/fixtures'
import { CandidateList } from './CandidateList'

function client() {
  return createApiClient({ baseUrl: 'http://api.test' })
}

function listResponse(items: ReturnType<typeof makeCandidate>[]) {
  return { items, next_cursor: null, snapshot_id: SNAPSHOT_ID }
}

describe('CandidateList', () => {
  it('shows score, band, strategy, status and abstention reason in a real table', async () => {
    stubFetch(() => jsonResponse(listResponse([makeCandidate()])))
    render(<CandidateList api={client()} projectId={PROJECT_ID} />)

    const table = await screen.findByTestId('candidates-list')
    expect(table.tagName).toBe('TABLE')
    expect(screen.getByRole('table', { name: 'Ranked discovery candidates' })).toBe(table)
    expect(screen.getAllByRole('columnheader').map((header) => header.textContent)).toEqual([
      'Score',
      'Band',
      'Strategy',
      'Status',
      'Abstention reason',
      'Brief',
    ])

    const row = screen.getByTestId(`candidate-row-${CANDIDATE_ID}`)
    expect(within(row).getByTestId(`candidate-score-${CANDIDATE_ID}`)).toHaveTextContent('78.5')
    expect(within(row).getByTestId(`candidate-band-${CANDIDATE_ID}`)).toHaveTextContent(
      'Panel review',
    )
    expect(within(row).getByTestId(`candidate-strategy-${CANDIDATE_ID}`)).toHaveTextContent(
      'Changed feasibility',
    )
    expect(within(row).getByTestId(`candidate-status-${CANDIDATE_ID}`)).toHaveTextContent(
      'Shortlisted',
    )
    expect(within(row).getByTestId(`candidate-abstain-reason-${CANDIDATE_ID}`)).toHaveTextContent(
      'None',
    )
  })

  it('renders the band and abstention reason exactly as the API sends them', async () => {
    stubFetch(() =>
      jsonResponse(
        listResponse([
          makeCandidate({
            score: 90,
            band: 'archive',
            status: 'deferred',
            abstain_reason: 'Waiting for a rights decision',
          }),
        ]),
      ),
    )
    render(<CandidateList api={client()} projectId={PROJECT_ID} />)

    expect(await screen.findByTestId(`candidate-band-${CANDIDATE_ID}`)).toHaveTextContent('Archive')
    expect(screen.getByTestId(`candidate-abstain-reason-${CANDIDATE_ID}`)).toHaveTextContent(
      'Waiting for a rights decision',
    )
  })

  it('does not derive a band from the score when the API sends null', async () => {
    stubFetch(() =>
      jsonResponse(listResponse([makeCandidate({ score: 90, band: null })])),
    )
    render(<CandidateList api={client()} projectId={PROJECT_ID} />)

    expect(await screen.findByTestId(`candidate-band-${CANDIDATE_ID}`)).toHaveTextContent('–')
  })

  it('does not invent an abstention reason from the status', async () => {
    stubFetch(() =>
      jsonResponse(
        listResponse([makeCandidate({ status: 'deferred', abstain_reason: null })]),
      ),
    )
    render(<CandidateList api={client()} projectId={PROJECT_ID} />)

    expect(await screen.findByTestId(`candidate-abstain-reason-${CANDIDATE_ID}`)).toHaveTextContent(
      'None',
    )
  })

  it('links each row to its decision brief with an accessible name', async () => {
    stubFetch(() => jsonResponse(listResponse([makeCandidate()])))
    render(<CandidateList api={client()} projectId={PROJECT_ID} />)

    const link = await screen.findByRole('link', { name: /open decision brief/i })
    expect(link).toHaveAttribute('href', `/candidates/${CANDIDATE_ID}/brief`)
  })

  it('shows the no_viable_proposal empty state when nothing is returned', async () => {
    stubFetch(() => jsonResponse(listResponse([])))
    render(<CandidateList api={client()} projectId={PROJECT_ID} />)

    expect(await screen.findByTestId('empty-state-no_viable_proposal')).toBeInTheDocument()
    expect(screen.queryByTestId('candidates-list')).not.toBeInTheDocument()
  })

  it('shows the no_access empty state on 403', async () => {
    stubFetch(() =>
      jsonResponse(
        {
          code: 'forbidden',
          message: 'actor lacks permission',
          field: null,
          retryable: false,
          trace_id: 'trace-403',
        },
        { status: 403 },
      ),
    )
    render(<CandidateList api={client()} projectId={PROJECT_ID} />)

    expect(await screen.findByTestId('empty-state-no_access')).toBeInTheDocument()
  })

  it('announces loading before data arrives', () => {
    stubFetch(() => new Promise<Response>(() => {}))
    render(<CandidateList api={client()} projectId={PROJECT_ID} />)

    expect(screen.getByRole('status')).toHaveTextContent(/loading candidates/i)
  })

  it('shows the error envelope and retries the request', async () => {
    let calls = 0
    stubFetch(() => {
      calls += 1
      if (calls === 1) {
        return jsonResponse(
          {
            code: 'internal_error',
            message: 'store unavailable',
            field: null,
            retryable: true,
            trace_id: 'trace-500',
          },
          { status: 500 },
        )
      }
      return jsonResponse(listResponse([makeCandidate()]))
    })
    render(<CandidateList api={client()} projectId={PROJECT_ID} />)

    expect(await screen.findByText(/store unavailable/)).toBeInTheDocument()
    expect(screen.getByText(/internal_error/)).toBeInTheDocument()
    expect(screen.getByText(/trace-500/)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /retry/i }))

    expect(await screen.findByTestId('candidates-list')).toBeInTheDocument()
    expect(calls).toBe(2)
  })
})
