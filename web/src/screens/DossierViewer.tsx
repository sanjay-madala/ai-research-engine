import type { AnalysisApi } from '../api/analysis'
import { ErrorPanel } from '../components/ErrorPanel'
import { Loading } from '../components/Loading'
import { useApiResource } from '../lib/useApiResource'

export interface DossierViewerProps {
  api: AnalysisApi
  rank: number
  onClose: () => void
}

/**
 * Shows one exported dossier. The markdown stays preformatted text: the
 * workspace renders the artefact as written, it never reinterprets it.
 */
export function DossierViewer({ api, rank, onClose }: DossierViewerProps) {
  const { state, reload } = useApiResource(() => api.getDossier(rank), [api, rank])

  return (
    <section
      className="dossier-viewer"
      data-testid="analysis-dossier-viewer"
      aria-label={`Dossier ${rank}`}
    >
      <header className="dossier-viewer__header">
        <h2>Dossier {rank}</h2>
        <button type="button" className="button button--quiet" onClick={onClose}>
          Close dossier
        </button>
      </header>

      {state.kind === 'loading' && <Loading label={`Loading dossier ${rank}`} />}

      {state.kind === 'error' && <ErrorPanel error={state.error} onRetry={reload} />}

      {state.kind === 'ready' && (
        <>
          <p className="muted">Forum: {state.data.forum}</p>
          <pre className="dossier-viewer__markdown">{state.data.markdown}</pre>
        </>
      )}
    </section>
  )
}
