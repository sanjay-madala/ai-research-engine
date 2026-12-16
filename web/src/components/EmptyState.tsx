export type EmptyReason =
  | 'no_evidence'
  | 'no_access'
  | 'unfinished_search'
  | 'no_viable_proposal'

export const EMPTY_STATE_REASONS: readonly EmptyReason[] = [
  'no_evidence',
  'no_access',
  'unfinished_search',
  'no_viable_proposal',
]

interface EmptyCopy {
  title: string
  description: string
}

const COPY: Record<EmptyReason, EmptyCopy> = {
  no_evidence: {
    title: 'No relevant evidence',
    description: 'No supporting or opposing evidence was found for this record.',
  },
  no_access: {
    title: 'No access',
    description: 'Your role does not have permission to view this record.',
  },
  unfinished_search: {
    title: 'Search unfinished',
    description: 'Discovery has not finished for this snapshot, so results are incomplete.',
  },
  no_viable_proposal: {
    title: 'No viable proposal',
    description: 'No candidate passed the eligibility gates, so there is nothing to review.',
  },
}

export function emptyStateCopy(reason: EmptyReason): EmptyCopy {
  return COPY[reason]
}

export function EmptyState({ reason }: { reason: EmptyReason }) {
  const copy = emptyStateCopy(reason)
  return (
    <section className="empty-state" data-testid={`empty-state-${reason}`} role="status">
      <h2 className="empty-state__title">{copy.title}</h2>
      <p className="empty-state__description">{copy.description}</p>
    </section>
  )
}
