import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { EMPTY_STATE_REASONS, EmptyState, emptyStateCopy } from './EmptyState'
import type { EmptyReason } from './EmptyState'

const EXPECTED: Record<EmptyReason, { title: RegExp; fragment: RegExp }> = {
  no_evidence: { title: /no relevant evidence/i, fragment: /evidence/i },
  no_access: { title: /no access/i, fragment: /permission/i },
  unfinished_search: { title: /search unfinished/i, fragment: /incomplete/i },
  no_viable_proposal: { title: /no viable proposal/i, fragment: /eligibility/i },
}

describe('EmptyState', () => {
  it.each(EMPTY_STATE_REASONS)('distinguishes the %s reason', (reason) => {
    render(<EmptyState reason={reason} />)

    const state = screen.getByTestId(`empty-state-${reason}`)
    expect(state).toBeInTheDocument()
    expect(state).toHaveTextContent(EXPECTED[reason].title)
    expect(state).toHaveTextContent(EXPECTED[reason].fragment)
    expect(state).toHaveAttribute('role', 'status')
  })

  it('never reuses one generic message across the four reasons', () => {
    const titles = EMPTY_STATE_REASONS.map((reason) => emptyStateCopy(reason).title)
    expect(new Set(titles).size).toBe(EMPTY_STATE_REASONS.length)
    const descriptions = EMPTY_STATE_REASONS.map((reason) => emptyStateCopy(reason).description)
    expect(new Set(descriptions).size).toBe(EMPTY_STATE_REASONS.length)
  })
})
