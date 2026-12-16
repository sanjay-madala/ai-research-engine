import { act, renderHook } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import { matchRoute, navigate, useRoute } from './router'

describe('matchRoute', () => {
  it('redirects the root route', () => {
    expect(matchRoute('/')).toEqual({ name: 'root' })
  })

  it('matches the candidate list', () => {
    expect(matchRoute('/candidates')).toEqual({ name: 'candidates' })
    expect(matchRoute('/candidates/')).toEqual({ name: 'candidates' })
  })

  it('matches a decision brief and decodes the candidate id', () => {
    expect(matchRoute('/candidates/abc-123/brief')).toEqual({
      name: 'brief',
      candidateId: 'abc-123',
    })
    expect(matchRoute('/candidates/a%20b/brief')).toEqual({
      name: 'brief',
      candidateId: 'a b',
    })
  })

  it('matches a claim viewer', () => {
    expect(matchRoute('/claims/claim-9')).toEqual({ name: 'claim', claimId: 'claim-9' })
  })

  it('reports unknown paths instead of silently falling back', () => {
    expect(matchRoute('/nope')).toEqual({ name: 'not_found', path: '/nope' })
    expect(matchRoute('/candidates/abc')).toEqual({ name: 'not_found', path: '/candidates/abc' })
  })
})

describe('useRoute', () => {
  beforeEach(() => {
    window.history.replaceState(null, '', '/')
  })

  it('follows client-side navigation', () => {
    const { result } = renderHook(() => useRoute())
    expect(result.current).toEqual({ name: 'root' })

    act(() => navigate('/candidates'))
    expect(result.current).toEqual({ name: 'candidates' })
    expect(window.location.pathname).toBe('/candidates')

    act(() => navigate('/claims/claim-1'))
    expect(result.current).toEqual({ name: 'claim', claimId: 'claim-1' })
  })

  it('can replace the current entry for redirects', () => {
    window.history.replaceState(null, '', '/')
    const before = window.history.length

    navigate('/candidates', { replace: true })

    expect(window.location.pathname).toBe('/candidates')
    expect(window.history.length).toBe(before)
  })

  it('reacts to popstate (back button)', () => {
    window.history.replaceState(null, '', '/candidates')
    const { result } = renderHook(() => useRoute())

    act(() => {
      window.history.pushState(null, '', '/claims/claim-2')
      window.dispatchEvent(new PopStateEvent('popstate'))
    })

    expect(result.current).toEqual({ name: 'claim', claimId: 'claim-2' })
  })
})
