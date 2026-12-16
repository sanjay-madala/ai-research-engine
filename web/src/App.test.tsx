import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import App from './App'
import { createApiClient } from './api/client'
import {
  CANDIDATE_ID,
  CLAIM_ID,
  PROJECT_ID,
  SNAPSHOT_ID,
  jsonResponse,
  makeCandidate,
  makeClaim,
  stubFetch,
} from './test/fixtures'

const client = createApiClient({ baseUrl: 'http://api.test' })

function renderAt(path: string) {
  window.history.replaceState(null, '', path)
  render(<App api={client} projectId={PROJECT_ID} />)
}

describe('App routing', () => {
  beforeEach(() => {
    window.history.replaceState(null, '', '/')
  })

  it('redirects / to /candidates', async () => {
    stubFetch(() =>
      jsonResponse({ items: [makeCandidate()], next_cursor: null, snapshot_id: SNAPSHOT_ID }),
    )
    renderAt('/')

    expect(await screen.findByRole('heading', { name: 'Candidates' })).toBeInTheDocument()
    expect(window.location.pathname).toBe('/candidates')
  })

  it('renders the decision brief route', async () => {
    stubFetch(() =>
      jsonResponse({ items: [makeCandidate()], next_cursor: null, snapshot_id: SNAPSHOT_ID }),
    )
    renderAt(`/candidates/${CANDIDATE_ID}/brief`)

    expect(await screen.findByTestId('decision-brief')).toBeInTheDocument()
  })

  it('renders the claim viewer route', async () => {
    stubFetch(() =>
      jsonResponse({ claim: makeClaim(), supporting: [], opposing: [], objections: [] }),
    )
    renderAt(`/claims/${CLAIM_ID}`)

    expect(await screen.findByTestId('claim-viewer')).toBeInTheDocument()
  })

  it('reports unknown routes', () => {
    renderAt('/unknown/path')

    expect(screen.getByRole('heading', { name: /page not found/i })).toBeInTheDocument()
    expect(screen.getByText('/unknown/path')).toBeInTheDocument()
  })

  it('navigates between screens with the primary nav', async () => {
    stubFetch(() =>
      jsonResponse({ items: [makeCandidate()], next_cursor: null, snapshot_id: SNAPSHOT_ID }),
    )
    renderAt('/candidates')
    await screen.findByTestId('candidates-list')

    fireEvent.click(screen.getByRole('link', { name: /open decision brief/i }))

    expect(await screen.findByTestId('decision-brief')).toBeInTheDocument()
    expect(window.location.pathname).toBe(`/candidates/${CANDIDATE_ID}/brief`)
  })
})
