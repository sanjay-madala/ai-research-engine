import { useId } from 'react'
import { isForbidden } from '../api/client'
import type { ClaimEvidenceResponse, Criticism, CriticismReply, EvidenceSpan } from '../api/types'
import { EmptyState } from '../components/EmptyState'
import { ErrorPanel } from '../components/ErrorPanel'
import { Loading } from '../components/Loading'
import { StatusBadge } from '../components/StatusBadge'
import { objectionStatus, versionDiffStatus } from '../lib/status'
import { useApiResource } from '../lib/useApiResource'
import type { ScreenProps } from './CandidateList'

function shortDigest(digest: string): string {
  return digest.length > 12 ? `${digest.slice(0, 12)}…` : digest
}

function EvidenceSection({ title, spans }: { title: string; spans: EvidenceSpan[] }) {
  const headingId = useId()
  return (
    <section className="evidence-section" aria-labelledby={headingId}>
      <h2 id={headingId}>
        {title} ({spans.length})
      </h2>
      {spans.length === 0 ? (
        <p className="muted">None reported.</p>
      ) : (
        <ul className="evidence-list">
          {spans.map((span) => (
            <li key={span.id} data-testid={`evidence-span-${span.id}`} className="evidence-span">
              <p className="evidence-span__locator">
                {span.locator}
                {span.page !== null ? ` (p. ${span.page})` : ''}
              </p>
              <p className="evidence-span__meta">
                Extractor {span.extractor}
                {span.confidence !== null ? ` · confidence ${span.confidence.toFixed(2)}` : ''}
                {` · offsets ${span.start_offset ?? '?'}–${span.end_offset ?? '?'}`}
              </p>
              <p className="evidence-span__digest">
                Text digest <code title={span.text_digest}>{shortDigest(span.text_digest)}</code>
              </p>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}

function ReplyContent({
  objection,
  replies,
}: {
  objection: Criticism
  replies: CriticismReply[]
}) {
  const matching = replies.filter((reply) => reply.criticism_id === objection.id)
  if (matching.length > 0) {
    return (
      <ul>
        {matching.map((reply) => (
          <li key={reply.id}>
            {reply.text}
            {reply.author ? <span className="muted"> — {reply.author}</span> : null}
          </li>
        ))}
      </ul>
    )
  }
  if (objection.response_ids.length > 0) {
    return (
      <ul>
        {objection.response_ids.map((responseId) => (
          <li key={responseId}>
            <code>{responseId}</code>
          </li>
        ))}
      </ul>
    )
  }
  return <span className="muted">No reply.</span>
}

function ObjectionTable({
  objections,
  replies,
}: {
  objections: Criticism[]
  replies: CriticismReply[]
}) {
  if (objections.length === 0) {
    return (
      <section className="objections">
        <h2>Objections</h2>
        <p className="muted">No objections recorded.</p>
      </section>
    )
  }
  return (
    <section className="objections">
      <h2>Objections</h2>
      <table className="data-table">
        <caption>Objections raised against this claim</caption>
        <thead>
          <tr>
            <th scope="col">Taxonomy</th>
            <th scope="col">Severity</th>
            <th scope="col">Status</th>
            <th scope="col">Source note</th>
            <th scope="col">Reply</th>
          </tr>
        </thead>
        <tbody>
          {objections.map((objection) => (
            <tr key={objection.id} data-testid={`objection-row-${objection.id}`}>
              <td>
                {objection.taxonomy.map((code) => (
                  <span key={code} className="code-chip">
                    {code}
                  </span>
                ))}
              </td>
              <td>{objection.severity}/4</td>
              <td data-testid={`objection-status-${objection.id}`}>
                <StatusBadge meta={objectionStatus(objection.current_status)} />
              </td>
              <td>{objection.source_note}</td>
              <td data-testid={`reply-${objection.id}`}>
                <ReplyContent objection={objection} replies={replies} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

function VersionDifferences({
  differences,
}: {
  differences: NonNullable<ClaimEvidenceResponse['version_differences']>
}) {
  const headingId = useId()
  if (differences.length === 0) return null
  return (
    <section className="version-differences" aria-labelledby={headingId}>
      <h2 id={headingId}>Version differences</h2>
      <ul>
        {differences.map((difference) => (
          <li
            key={difference.version_id}
            data-testid={`version-diff-${difference.version_id}`}
            className="version-diff"
          >
            <p>
              <StatusBadge meta={versionDiffStatus(difference.status)} />{' '}
              {difference.explanation}
              {difference.remains_open ? (
                <span className="muted"> · remains open</span>
              ) : null}
            </p>
            {difference.field_differences && difference.field_differences.length > 0 ? (
              <ul className="version-diff__fields">
                {difference.field_differences.map((field) => (
                  <li key={field.field}>
                    <strong>{field.field}</strong>: {field.earlier ?? '∅'} → {field.later ?? '∅'} (
                    {field.kind})
                  </li>
                ))}
              </ul>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  )
}

export function ClaimViewer({
  api,
  projectId,
  claimId,
}: ScreenProps & { claimId: string }) {
  const { state, reload } = useApiResource(
    () => api.getClaimEvidence(projectId, claimId),
    [api, projectId, claimId],
  )

  if (state.kind === 'loading') {
    return (
      <section className="screen">
        <Loading label="Loading claim evidence" />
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

  const data = state.data
  const hasEvidence =
    data.supporting.length > 0 || data.opposing.length > 0 || data.objections.length > 0
  const searchComplete = data.search_complete !== false
  const replies = data.replies ?? []

  return (
    <article className="screen claim-viewer" data-testid="claim-viewer" aria-labelledby="claim-heading">
      <header className="page-header">
        <h1 id="claim-heading">Claim</h1>
        <p data-testid="claim-text" className="claim-viewer__text">
          {data.claim.text}
        </p>
        <p className="muted">
          {data.claim.claim_type}
          {data.claim.population ? ` · population: ${data.claim.population}` : ''}
          {data.claim.outcome ? ` · outcome: ${data.claim.outcome}` : ''} · revision{' '}
          {data.claim.revision}
        </p>
      </header>

      <section
        className="official-decision"
        data-testid="official-decision"
        aria-labelledby="official-decision-heading"
      >
        <h2 id="official-decision-heading">Official decision</h2>
        {data.official_decision ? (
          <>
            <p className="official-decision__verdict">{data.official_decision.decision}</p>
            {data.official_decision.rationale ? <p>{data.official_decision.rationale}</p> : null}
            {data.official_decision.source ? (
              <p className="muted">Source: {data.official_decision.source}</p>
            ) : null}
          </>
        ) : (
          <p className="muted">Not reported for this claim.</p>
        )}
      </section>

      {!hasEvidence ? (
        searchComplete ? (
          <EmptyState reason="no_evidence" />
        ) : (
          <EmptyState reason="unfinished_search" />
        )
      ) : (
        <>
          {!searchComplete && (
            <p role="status" className="notice">
              Search unfinished: evidence may be incomplete.
            </p>
          )}
          <EvidenceSection title="Supporting evidence" spans={data.supporting} />
          <EvidenceSection title="Opposing evidence" spans={data.opposing} />
          <ObjectionTable objections={data.objections} replies={replies} />
        </>
      )}

      <VersionDifferences differences={data.version_differences ?? []} />
    </article>
  )
}
