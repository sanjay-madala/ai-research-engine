import { useSyncExternalStore } from 'react'

/**
 * Minimal history router: no dependency, real URLs, back-button friendly.
 * Routes are fixed by docs/contracts/ui-contract.md.
 */
export type Route =
  | { name: 'root' }
  | { name: 'candidates' }
  | { name: 'brief'; candidateId: string }
  | { name: 'claim'; claimId: string }
  | { name: 'analysis' }
  | { name: 'not_found'; path: string }

const ROUTE_EVENT = 'secondlook:route'

function segments(pathname: string): string[] {
  return pathname.split('/').filter((segment) => segment !== '')
}

export function matchRoute(pathname: string): Route {
  const parts = segments(pathname)
  if (parts.length === 0) return { name: 'root' }
  if (parts.length === 1 && parts[0] === 'candidates') return { name: 'candidates' }
  if (parts.length === 3 && parts[0] === 'candidates' && parts[2] === 'brief') {
    return { name: 'brief', candidateId: decodeURIComponent(parts[1]) }
  }
  if (parts.length === 2 && parts[0] === 'claims') {
    return { name: 'claim', claimId: decodeURIComponent(parts[1]) }
  }
  if (parts.length === 1 && parts[0] === 'analysis') return { name: 'analysis' }
  return { name: 'not_found', path: pathname }
}

export function navigate(to: string, options: { replace?: boolean } = {}): void {
  if (options.replace) {
    window.history.replaceState(null, '', to)
  } else {
    window.history.pushState(null, '', to)
  }
  window.dispatchEvent(new Event(ROUTE_EVENT))
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener('popstate', onChange)
  window.addEventListener(ROUTE_EVENT, onChange)
  return () => {
    window.removeEventListener('popstate', onChange)
    window.removeEventListener(ROUTE_EVENT, onChange)
  }
}

function getPathname(): string {
  return window.location.pathname
}

export function useRoute(): Route {
  return matchRoute(useSyncExternalStore(subscribe, getPathname))
}
