import type { StatusMeta } from '../lib/status'

/** Renders a status label with its tone; the tone is always decided in lib/status. */
export function StatusBadge({ meta }: { meta: StatusMeta | null }) {
  if (meta === null) {
    return (
      <span className="status-badge" data-tone="neutral">
        –
      </span>
    )
  }
  return (
    <span className="status-badge" data-tone={meta.tone}>
      {meta.label}
    </span>
  )
}
