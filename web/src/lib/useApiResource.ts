import { useCallback, useEffect, useState } from 'react'

export type LoadState<T> =
  | { kind: 'loading' }
  | { kind: 'error'; error: unknown }
  | { kind: 'ready'; data: T }

/**
 * Runs one API load per dependency change and exposes a retry.
 * The loader is read from the render that triggered the effect; `deps`
 * decides when a new request is made.
 */
export function useApiResource<T>(
  load: () => Promise<T>,
  deps: readonly unknown[],
): { state: LoadState<T>; reload: () => void } {
  const [attempt, setAttempt] = useState(0)
  const [state, setState] = useState<LoadState<T>>({ kind: 'loading' })

  useEffect(() => {
    let cancelled = false
    setState({ kind: 'loading' })
    load().then(
      (data) => {
        if (!cancelled) setState({ kind: 'ready', data })
      },
      (error: unknown) => {
        if (!cancelled) setState({ kind: 'error', error })
      },
    )
    return () => {
      cancelled = true
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, attempt])

  const reload = useCallback(() => setAttempt((current) => current + 1), [])
  return { state, reload }
}
