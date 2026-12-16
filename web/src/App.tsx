import { useEffect } from 'react'
import type { ApiClient } from './api/client'
import { Link } from './components/Link'
import { navigate, useRoute } from './lib/router'
import { CandidateList } from './screens/CandidateList'
import { ClaimViewer } from './screens/ClaimViewer'
import { DecisionBrief } from './screens/DecisionBrief'

export interface AppProps {
  api: ApiClient
  projectId: string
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

export function App({ api, projectId }: AppProps) {
  const route = useRoute()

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
        {route.name === 'not_found' && <NotFound path={route.path} />}
      </main>
    </div>
  )
}

export default App
