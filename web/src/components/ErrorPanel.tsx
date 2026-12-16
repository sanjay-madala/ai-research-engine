import { useId } from 'react'
import { ApiError } from '../api/client'

interface ErrorDetails {
  message: string
  code: string | null
  traceId: string | null
}

function describe(error: unknown): ErrorDetails {
  if (error instanceof ApiError) {
    return {
      message: error.envelope.message,
      code: error.envelope.code,
      traceId: error.envelope.trace_id,
    }
  }
  if (error instanceof Error) {
    return { message: error.message, code: null, traceId: null }
  }
  return { message: 'Unknown error', code: null, traceId: null }
}

export function ErrorPanel({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const headingId = useId()
  const { message, code, traceId } = describe(error)
  return (
    <section className="error-panel" role="alert" aria-labelledby={headingId}>
      <h2 id={headingId}>Could not load this view</h2>
      <p>{message}</p>
      {code !== null && (
        <p className="muted">
          Code: <code>{code}</code>
        </p>
      )}
      {traceId !== null && (
        <p className="muted">
          Trace: <code>{traceId}</code>
        </p>
      )}
      {onRetry !== undefined && (
        <button type="button" className="button" onClick={onRetry}>
          Retry
        </button>
      )}
    </section>
  )
}
