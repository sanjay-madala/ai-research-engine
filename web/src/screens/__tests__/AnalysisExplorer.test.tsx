import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createAnalysisApi, DEFAULT_ANALYSIS_PROJECT_ID } from '../../api/analysis'
import type { DossierListResponse, DossierSummary } from '../../api/analysis'
import { createApiClient } from '../../api/client'
import { PROJECT_ID, jsonResponse, stubFetch } from '../../test/fixtures'
import App from '../../App'
import { AnalysisExplorer } from '../AnalysisExplorer'

function analysisClient() {
  return createAnalysisApi({ baseUrl: 'http://api.test' })
}

function makeDossier(overrides: Partial<DossierSummary> = {}): DossierSummary {
  return {
    rank: 1,
    forum: 'ICLR',
    title: 'Calibrated forecasts under sensor drift',
    year: 2025,
    weight: 0.82,
    codes: ['BASE', 'STAT'],
    snippet: 'We study calibration of forecasts after sensor recalibration.',
    ...overrides,
  }
}

function makeListResponse(overrides: Partial<DossierListResponse> = {}): DossierListResponse {
  return {
    items: [makeDossier()],
    next_cursor: null,
    facets: {
      years: { '2025': 136, '2024': 40 },
      codes: { BASE: 812, STAT: 120 },
    },
    ...overrides,
  }
}

function lastRequestUrl(fetchMock: ReturnType<typeof stubFetch>): URL {
  const [url] = fetchMock.mock.calls[fetchMock.mock.calls.length - 1]
  return new URL(String(url))
}

describe('AnalysisExplorer', () => {
  it('renders the workspace with search, filters and result rows from the fixture', async () => {
    stubFetch(() => jsonResponse(makeListResponse()))
    render(<AnalysisExplorer api={analysisClient()} />)

    expect(screen.getByTestId('analysis-explorer')).toBeInTheDocument()
    expect(screen.getByTestId('analysis-search-input')).toBeInTheDocument()
    expect(screen.getByTestId('analysis-year-filter')).toBeInTheDocument()
    expect(screen.getByTestId('analysis-code-filter')).toBeInTheDocument()

    const row = await screen.findByTestId('analysis-result-row-1')
    expect(within(row).getByText('Calibrated forecasts under sensor drift')).toBeInTheDocument()
    expect(within(row).getByText(/2025/)).toBeInTheDocument()
    expect(within(row).getByText(/0\.82/)).toBeInTheDocument()
    expect(within(row).getByText('BASE')).toBeInTheDocument()
    expect(within(row).getByText('STAT')).toBeInTheDocument()
  })

  it('populates the year and code filters from the response facets', async () => {
    stubFetch(() => jsonResponse(makeListResponse()))
    render(<AnalysisExplorer api={analysisClient()} />)

    await screen.findByTestId('analysis-result-row-1')

    const yearFilter = screen.getByTestId('analysis-year-filter')
    expect(within(yearFilter).getByRole('option', { name: /all years/i })).toBeInTheDocument()
    expect(within(yearFilter).getByRole('option', { name: /2025/ })).toBeInTheDocument()
    expect(within(yearFilter).getByRole('option', { name: /2024/ })).toBeInTheDocument()

    const codeFilter = screen.getByTestId('analysis-code-filter')
    expect(within(codeFilter).getByRole('option', { name: /all codes/i })).toBeInTheDocument()
    expect(within(codeFilter).getByRole('option', { name: /BASE/ })).toBeInTheDocument()
    expect(within(codeFilter).getByRole('option', { name: /STAT/ })).toBeInTheDocument()
  })

  it('sends the search text, year and code as query parameters when they change', async () => {
    const fetchMock = stubFetch(() => jsonResponse(makeListResponse()))
    render(<AnalysisExplorer api={analysisClient()} />)
    await screen.findByTestId('analysis-result-row-1')

    fireEvent.change(screen.getByTestId('analysis-search-input'), {
      target: { value: 'calibration' },
    })
    fireEvent.change(screen.getByTestId('analysis-year-filter'), { target: { value: '2025' } })
    fireEvent.change(screen.getByTestId('analysis-code-filter'), { target: { value: 'BASE' } })

    await waitFor(() => {
      const url = lastRequestUrl(fetchMock)
      expect(url.pathname).toBe(`/v1/projects/${DEFAULT_ANALYSIS_PROJECT_ID}/analysis/dossiers`)
      expect(url.searchParams.get('query')).toBe('calibration')
      expect(url.searchParams.get('year')).toBe('2025')
      expect(url.searchParams.get('code')).toBe('BASE')
    })
  })

  it('opens the dossier viewer with the markdown for the clicked row', async () => {
    stubFetch((url) => {
      const parsed = new URL(url)
      if (parsed.pathname === `/v1/projects/${DEFAULT_ANALYSIS_PROJECT_ID}/analysis/dossiers/1`) {
        return jsonResponse({
          rank: 1,
          forum: 'ICLR',
          markdown: '# Dossier 1\n\nClaim: forecasts stay calibrated.',
        })
      }
      return jsonResponse(makeListResponse())
    })
    render(<AnalysisExplorer api={analysisClient()} />)

    fireEvent.click(await screen.findByRole('button', { name: /open dossier 1/i }))

    const viewer = await screen.findByTestId('analysis-dossier-viewer')
    expect(await within(viewer).findByText(/forecasts stay calibrated/i)).toBeInTheDocument()
    expect(within(viewer).getByText(/# Dossier 1/)).toBeInTheDocument()
  })

  it('shows a no-results message when the corpus returns nothing', async () => {
    stubFetch(() =>
      jsonResponse(makeListResponse({ items: [], facets: { years: {}, codes: {} } })),
    )
    render(<AnalysisExplorer api={analysisClient()} />)

    expect(await screen.findByText(/no dossiers match/i)).toBeInTheDocument()
  })

  it('notes when the analysis API is unavailable and retries the request', async () => {
    let calls = 0
    stubFetch(() => {
      calls += 1
      if (calls === 1) {
        return Promise.reject(new TypeError('Failed to fetch'))
      }
      return jsonResponse(makeListResponse())
    })
    render(<AnalysisExplorer api={analysisClient()} />)

    expect(await screen.findByText(/analysis api is unavailable/i)).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /retry/i }))

    expect(await screen.findByTestId('analysis-result-row-1')).toBeInTheDocument()
    expect(calls).toBe(2)
  })

  it('pages forward with the next cursor', async () => {
    const fetchMock = stubFetch((url) => {
      const parsed = new URL(url)
      if (parsed.searchParams.get('cursor') === '25') {
        return jsonResponse(
          makeListResponse({ items: [makeDossier({ rank: 26, title: 'Second page dossier' })] }),
        )
      }
      return jsonResponse(makeListResponse({ next_cursor: '25' }))
    })
    render(<AnalysisExplorer api={analysisClient()} />)
    await screen.findByTestId('analysis-result-row-1')

    fireEvent.click(screen.getByRole('button', { name: /next page/i }))

    expect(await screen.findByTestId('analysis-result-row-26')).toBeInTheDocument()
    expect(lastRequestUrl(fetchMock).searchParams.get('cursor')).toBe('25')
  })

  it('is reachable from the /analysis route', async () => {
    stubFetch(() => jsonResponse(makeListResponse()))
    window.history.replaceState(null, '', '/analysis')

    render(<App api={createApiClient({ baseUrl: 'http://api.test' })} projectId={PROJECT_ID} />)

    expect(await screen.findByTestId('analysis-explorer')).toBeInTheDocument()
  })
})
