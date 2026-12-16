import { useEffect, useMemo } from 'react'
import { createAnalysisApi } from './api/analysis'
import type { AnalysisApi } from './api/analysis'
import type { ApiClient } from './api/client'
import { apiBaseUrlFromEnv } from './api/client'
import { Link } from './components/Link'
import { navigate, useRoute } from './lib/router'
import { AnalysisExplorer } from './screens/AnalysisExplorer'
import { CandidateList } from './screens/CandidateList'
import { ClaimViewer } from './screens/ClaimViewer'
import { DecisionBrief } from './screens/DecisionBrief'

export interface AppProps {
  api: ApiClient
  projectId: string
  analysisApi?: AnalysisApi
}

function NotFound({ path }: { path: string }) {
  return (
    <section className="screen not-found">
      <h1>Page not found</h1>
      <p>
        No route matches <code>{path}</code>.
      </p>
      <Link to="/candidates">Go to candidates</Link>
    </section>
  )
}

export function App({ api, projectId, analysisApi }: AppProps) {
  const route = useRoute()
  const analysis = useMemo(
    () => analysisApi ?? createAnalysisApi({ baseUrl: apiBaseUrlFromEnv(), projectId }),
    [analysisApi, projectId],
  )

  useEffect(() => {
    if (route.name === 'root') {
      navigate('/candidates', { replace: true })
    }
  }, [route.name])

  return (
    <div className="app-shell">
      <header className="app-header">
        <p className="app-header__brand">SecondLook</p>
        <nav aria-label="Primary">
          <Link to="/candidates">Candidates</Link>
          <Link to="/analysis">Analysis</Link>
        </nav>
      </header>
      <main className="app-main">
        {route.name === 'candidates' && <CandidateList api={api} projectId={projectId} />}
        {route.name === 'brief' && (
          <DecisionBrief api={api} projectId={projectId} candidateId={route.candidateId} />
        )}
        {route.name === 'claim' && (
          <ClaimViewer api={api} projectId={projectId} claimId={route.claimId} />
        )}
        {route.name === 'analysis' && <AnalysisExplorer api={analysis} />}
        {route.name === 'not_found' && <NotFound path={route.path} />}
      </main>
    </div>
  )
}

export default App
