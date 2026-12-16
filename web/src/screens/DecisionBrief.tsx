import { useId } from 'react'
import type { ReactNode } from 'react'
import { isForbidden } from '../api/client'
import type { Candidate } from '../api/types'
import { EmptyState } from '../components/EmptyState'
import { ErrorPanel } from '../components/ErrorPanel'
import { Link } from '../components/Link'
import { Loading } from '../components/Loading'
import { StatusBadge } from '../components/StatusBadge'
import { bandStatus, candidateStatus, formatScore, strategyLabel } from '../lib/status'
import { useApiResource } from '../lib/useApiResource'
import type { ScreenProps } from './CandidateList'

function BriefField({
  id,
  term,
  children,
}: {
  id: string
  term: string
  children: ReactNode
}) {
  return (
    <div className="brief__field" data-testid={id}>
      <dt>{term}</dt>
      <dd>{children}</dd>
    </div>
  )
}

function SourceLink({ id, href }: { id: string; href: string }) {
  if (href.startsWith('/')) {
    return (
      <Link to={href} data-testid={id}>
        {href}
      </Link>
    )
  }
  return (
    <a data-testid={id} href={href} target="_blank" rel="noreferrer">
      {href}
    </a>
  )
}

export function DecisionBrief({
  api,
  projectId,
  candidateId,
}: ScreenProps & { candidateId: string }) {
  const sourcesHeadingId = useId()
  const { state, reload } = useApiResource(
    () => api.listCandidates(projectId),
    [api, projectId],
  )

  if (state.kind === 'loading') {
    return (
      <section className="screen">
        <Loading label="Loading decision brief" />
      </section>
    )
  }

  if (state.kind === 'error') {
    return (
      <section className="screen">
        {isForbidden(state.error) ? (
          <EmptyState reason="no_access" />
        ) : (
          <ErrorPanel error={state.error} onRetry={reload} />
        )}
      </section>
    )
  }

  const candidate: Candidate | undefined = state.data.items.find(
    (item) => item.id === candidateId,
  )
  if (candidate === undefined) {
    return (
      <section className="screen">
        <h1>Candidate not found</h1>
        <p className="muted">No candidate with id <code>{candidateId}</code> is in the list payload.</p>
        <Link to="/candidates">Back to candidates</Link>
      </section>
    )
  }

  const brief = candidate.brief ?? null
  const priorWork = brief?.nearest_prior_work ?? candidate.nearest_work_ids
  const sourceLinks =
    brief !== null && brief.source_links.length > 0
      ? brief.source_links
      : candidate.source_claim_ids.map((claimId) => `/claims/${claimId}`)

  return (
    <article className="screen brief" data-testid="decision-brief" aria-labelledby="brief-heading">
      <header className="page-header">
        <Link to="/candidates">← Back to candidates</Link>
        <h1 id="brief-heading">Decision brief</h1>
        <p className="brief__meta">
          <StatusBadge meta={candidateStatus(candidate.status)} />{' '}
          <StatusBadge meta={bandStatus(candidate.band)} />{' '}
          <span className="muted">
            {strategyLabel(candidate.strategy)} · score {formatScore(candidate.score)}
          </span>
        </p>
      </header>

      <dl className="brief__grid">
        <BriefField id="brief-question" term="Question">
          {brief?.question ?? candidate.proposed_change}
        </BriefField>
        <BriefField id="brief-objection" term="Strongest objection">
          {brief?.strongest_objection ?? candidate.counterargument}
        </BriefField>
        <BriefField id="brief-changed-condition" term="Changed condition">
          {brief?.changed_condition ?? candidate.proposed_change}
        </BriefField>
        <BriefField id="brief-prior-work" term="Nearest prior work">
          <ul>
            {priorWork.map((work) => (
              <li key={work}>{work}</li>
            ))}
          </ul>
        </BriefField>
        <BriefField id="brief-experiment" term="Proposed experiment">
          {brief?.proposed_experiment ??
            `${candidate.prediction} Primary metric: ${candidate.primary_metric}.`}
        </BriefField>
        <BriefField id="brief-disproof" term="Disproof criterion">
          {brief?.disproof_criterion ?? candidate.failure_condition}
        </BriefField>
        <BriefField id="brief-hours" term="Estimated hours">
          {brief?.estimated_hours != null
            ? `${brief.estimated_hours} h`
            : 'Pending protocol draft'}
        </BriefField>
        <BriefField id="brief-spend" term="Spend ceiling">
          {brief?.spend_ceiling_usd != null
            ? `$${brief.spend_ceiling_usd.toFixed(2)}`
            : 'Pending protocol draft'}
        </BriefField>
        <BriefField id="brief-confidence" term="Confidence limits">
          {candidate.confidence_low !== null && candidate.confidence_high !== null
            ? `[${candidate.confidence_low}, ${candidate.confidence_high}]`
            : 'Not estimated'}
        </BriefField>
      </dl>

      <section className="brief__sources" aria-labelledby={sourcesHeadingId}>
        <h2 id={sourcesHeadingId}>Source links</h2>
        {sourceLinks.length === 0 ? (
          <p className="muted">No source links reported.</p>
        ) : (
          <ul>
            {sourceLinks.map((source, index) => (
              <li key={`${source}-${index}`}>
                <SourceLink id={`brief-source-link-${index}`} href={source} />
              </li>
            ))}
          </ul>
        )}
      </section>

      <p className="muted">A score cannot approve spending.</p>
    </article>
  )
}
