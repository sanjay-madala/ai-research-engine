import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import { apiBaseUrlFromEnv, createApiClient } from './api/client'
import './styles/tokens.css'
import './styles/app.css'

const DEFAULT_PROJECT_ID = '00000000-0000-4000-8000-000000000000'

const api = createApiClient({
  baseUrl: apiBaseUrlFromEnv(),
  actor: import.meta.env.VITE_ACTOR,
  role: import.meta.env.VITE_ROLE,
})

const projectId = import.meta.env.VITE_PROJECT_ID ?? DEFAULT_PROJECT_ID

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App api={api} projectId={projectId} />
  </StrictMode>,
)
