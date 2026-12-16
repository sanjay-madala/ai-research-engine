import { useMemo, useState } from 'react'
import { ApiError } from '../api/client'
import type { AnalysisApi, DossierFacets, DossierSummary } from '../api/analysis'
import { ErrorPanel } from '../components/ErrorPanel'
import { Loading } from '../components/Loading'
import { useApiResource } from '../lib/useApiResource'
import { DossierViewer } from './DossierViewer'
import { QAPanel } from './QAPanel'

export interface AnalysisExplorerProps {
  api: AnalysisApi
}

interface Page {
  stack: (string | null)[]
  index: number
}

const FIRST_PAGE: Page = { stack: [null], index: 0 }
const EMPTY_FACETS: DossierFacets = { years: {}, codes: {} }

function sortedFacetEntries(facets: Record<string, number>): [string, number][] {
  return Object.entries(facets).sort(([left], [right]) => right.localeCompare(left))
}

function ResultRow({ dossier, onOpen }: { dossier: DossierSummary; onOpen: () => void }) {
  return (
    <li className="analysis-result" data-testid={`analysis-result-row-${dossier.rank}`}>
      <button
        type="button"
        className="analysis-result__button"
        onClick={onOpen}
        aria-label={`Open dossier ${dossier.rank}: ${dossier.title}`}
      >
        <span className="analysis-result__rank">#{dossier.rank}</span>
        <span className="analysis-result__title">{dossier.title}</span>
        <span className="analysis-result__meta">
          {dossier.year} · {dossier.forum} · weight {dossier.weight.toFixed(2)}
        </span>
        <span className="analysis-result__codes">
          {dossier.codes.map((code) => (
            <span key={code} className="code-chip">
              {code}
            </span>
          ))}
        </span>
        <span className="analysis-result__snippet">{dossier.snippet}</span>
      </button>
    </li>
  )
}

/**
 * Analysis workspace: browse the exported dossiers with search and facet
 * filters, open one dossier, and ask the corpus a question.
 */
export function AnalysisExplorer({ api }: AnalysisExplorerProps) {
  const [query, setQuery] = useState('')
  const [year, setYear] = useState('')
  const [code, setCode] = useState('')
  const [page, setPage] = useState<Page>(FIRST_PAGE)
  const [facets, setFacets] = useState<DossierFacets>(EMPTY_FACETS)
  const [selectedRank, setSelectedRank] = useState<number | null>(null)

  const cursor = page.stack[page.index]

  const request = useMemo(
    () => ({
      query: query.trim() === '' ? undefined : query.trim(),
      year: year === '' ? undefined : Number(year),
      code: code === '' ? undefined : code,
      cursor,
    }),
    [query, year, code, cursor],
  )

  const { state, reload } = useApiResource(async () => {
    const data = await api.listDossiers(request)
    // Remember the facets so the filter options do not blink away while the
    // next filtered request is in flight.
    setFacets(data.facets)
    return data
  }, [api, request])

  function resetPage() {
    setPage(FIRST_PAGE)
  }

  return (
    <section className="screen analysis-explorer" data-testid="analysis-explorer" aria-labelledby="analysis-heading">
      <header className="page-header">
        <h1 id="analysis-heading">Analysis workspace</h1>
        <p className="muted">Browse the exported dossiers, read one in full, or ask the corpus.</p>
      </header>

      <div className="analysis-filters">
        <label className="analysis-filters__field analysis-filters__field--search">
          <span>Search</span>
          <input
            type="search"
            className="input"
            data-testid="analysis-search-input"
            value={query}
            placeholder="Search dossier titles and bodies"
            onChange={(event) => {
              setQuery(event.target.value)
              resetPage()
            }}
          />
        </label>
        <label className="analysis-filters__field">
          <span>Year</span>
          <select
            className="input"
            data-testid="analysis-year-filter"
            value={year}
            onChange={(event) => {
              setYear(event.target.value)
              resetPage()
            }}
          >
            <option value="">All years</option>
            {sortedFacetEntries(facets.years).map(([value, count]) => (
              <option key={value} value={value}>
                {value} ({count})
              </option>
            ))}
          </select>
        </label>
        <label className="analysis-filters__field">
          <span>Code</span>
          <select
            className="input"
            data-testid="analysis-code-filter"
            value={code}
            onChange={(event) => {
              setCode(event.target.value)
              resetPage()
            }}
          >
            <option value="">All codes</option>
            {sortedFacetEntries(facets.codes).map(([value, count]) => (
              <option key={value} value={value}>
                {value} ({count})
              </option>
            ))}
          </select>
        </label>
      </div>

      {state.kind === 'loading' && <Loading label="Loading dossiers" />}

      {state.kind === 'error' && (
        <>
          {!(state.error instanceof ApiError) && (
            <p className="notice" role="status">
              The analysis API is unavailable. Check that the backend is running at the configured
              URL, then retry.
            </p>
          )}
          <ErrorPanel error={state.error} onRetry={reload} />
        </>
      )}

      {state.kind === 'ready' &&
        (state.data.items.length === 0 ? (
          <p className="analysis-empty" role="status">
            No dossiers match these filters.
          </p>
        ) : (
          <ul className="analysis-results" aria-label="Dossier results">
            {state.data.items.map((dossier) => (
              <ResultRow
                key={dossier.rank}
                dossier={dossier}
                onOpen={() => setSelectedRank(dossier.rank)}
              />
            ))}
          </ul>
        ))}

      {state.kind === 'ready' && (
        <nav className="analysis-pagination" aria-label="Dossier pages">
          <button
            type="button"
            className="button button--quiet"
            disabled={page.index === 0}
            onClick={() => setPage((current) => ({ ...current, index: current.index - 1 }))}
          >
            Previous page
          </button>
          <button
            type="button"
            className="button button--quiet"
            disabled={state.data.next_cursor === null}
            onClick={() =>
              setPage((current) => ({
                stack: [...current.stack.slice(0, current.index + 1), state.data.next_cursor],
                index: current.index + 1,
              }))
            }
          >
            Next page
          </button>
        </nav>
      )}

      {selectedRank !== null && (
        <DossierViewer api={api} rank={selectedRank} onClose={() => setSelectedRank(null)} />
      )}

      <QAPanel api={api} />
    </section>
  )
}
