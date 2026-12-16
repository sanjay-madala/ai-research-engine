import type { ApiClient } from '../api/client'
import { isForbidden } from '../api/client'
import { EmptyState } from '../components/EmptyState'
import { ErrorPanel } from '../components/ErrorPanel'
import { Link } from '../components/Link'
import { Loading } from '../components/Loading'
import { StatusBadge } from '../components/StatusBadge'
import {
  abstentionReason,
  bandStatus,
  candidateBand,
  candidateStatus,
  formatScore,
  strategyLabel,
} from '../lib/status'
import { useApiResource } from '../lib/useApiResource'

export interface ScreenProps {
  api: ApiClient
  projectId: string
}

export function CandidateList({ api, projectId }: ScreenProps) {
  const { state, reload } = useApiResource(
    () => api.listCandidates(projectId),
    [api, projectId],
  )

  return (
    <section className="screen" aria-labelledby="candidates-heading">
      <header className="page-header">
        <h1 id="candidates-heading">Candidates</h1>
        {state.kind === 'ready' && state.data.snapshot_id !== null && (
          <p className="muted">
            Snapshot <code>{state.data.snapshot_id}</code>
          </p>
        )}
      </header>

      {state.kind === 'loading' && <Loading label="Loading candidates" />}

      {state.kind === 'error' &&
        (isForbidden(state.error) ? (
          <EmptyState reason="no_access" />
        ) : (
          <ErrorPanel error={state.error} onRetry={reload} />
        ))}

      {state.kind === 'ready' &&
        (state.data.items.length === 0 ? (
          <EmptyState reason="no_viable_proposal" />
        ) : (
          <table data-testid="candidates-list" className="data-table">
            <caption>Ranked discovery candidates</caption>
            <thead>
              <tr>
                <th scope="col">Score</th>
                <th scope="col">Band</th>
                <th scope="col">Strategy</th>
                <th scope="col">Status</th>
                <th scope="col">Abstention reason</th>
                <th scope="col">Brief</th>
              </tr>
            </thead>
            <tbody>
              {state.data.items.map((candidate) => (
                <tr key={candidate.id} data-testid={`candidate-row-${candidate.id}`}>
                  <td data-testid={`candidate-score-${candidate.id}`}>
                    {formatScore(candidate.score)}
                  </td>
                  <td data-testid={`candidate-band-${candidate.id}`}>
                    <StatusBadge meta={bandStatus(candidateBand(candidate))} />
                  </td>
                  <td data-testid={`candidate-strategy-${candidate.id}`}>
                    {strategyLabel(candidate.strategy)}
                  </td>
                  <td data-testid={`candidate-status-${candidate.id}`}>
                    <StatusBadge meta={candidateStatus(candidate.status)} />
                  </td>
                  <td data-testid={`candidate-abstain-reason-${candidate.id}`}>
                    {abstentionReason(candidate)}
                  </td>
                  <td>
                    <Link
                      to={`/candidates/${candidate.id}/brief`}
                      aria-label={`Open decision brief for ${strategyLabel(candidate.strategy)} candidate ${candidate.id}`}
                    >
                      Open brief
                    </Link>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
    </section>
  )
}
