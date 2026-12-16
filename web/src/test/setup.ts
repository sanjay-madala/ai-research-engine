import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach, beforeEach, vi } from 'vitest'

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.reject(new Error('Network disabled in tests: stub fetch per test'))),
  )
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})
