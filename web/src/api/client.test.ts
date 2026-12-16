import { describe, expect, it } from 'vitest'
import {
  CLAIM_ID,
  PROJECT_ID,
  SNAPSHOT_ID,
  jsonResponse,
  makeCandidate,
  makeClaim,
  makeCriticism,
  makeSpan,
  stubFetch,
  textResponse,
} from '../test/fixtures'
import {
  ApiError,
  DEFAULT_API_BASE_URL,
  createApiClient,
} from './client'

describe('api client', () => {
  it('defaults to the local backend base URL', () => {
    expect(DEFAULT_API_BASE_URL).toBe('http://localhost:8000')
  })

  it('lists candidates from the project-scoped endpoint with auth headers', async () => {
    const candidate = makeCandidate()
    const fetchMock = stubFetch(() =>
      jsonResponse({ items: [candidate], next_cursor: null, snapshot_id: SNAPSHOT_ID }),
    )
    const client = createApiClient({
      baseUrl: 'http://api.test/',
      actor: 'alice@example.org',
      role: 'reader',
    })

    const page = await client.listCandidates(PROJECT_ID)

    expect(page.items).toHaveLength(1)
    expect(page.items[0].id).toBe(candidate.id)
    expect(fetchMock).toHaveBeenCalledTimes(1)
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe(`http://api.test/v1/projects/${PROJECT_ID}/candidates`)
    expect(init?.headers).toMatchObject({
      Accept: 'application/json',
      'X-Actor': 'alice@example.org',
      'X-Role': 'reader',
    })
  })

  it('passes list filters as query parameters', async () => {
    const fetchMock = stubFetch(() =>
      jsonResponse({ items: [], next_cursor: null, snapshot_id: null }),
    )
    const client = createApiClient({ baseUrl: 'http://api.test' })

    await client.listCandidates(PROJECT_ID, { status: 'shortlisted', min_score: 55, limit: 10 })

    const [url] = fetchMock.mock.calls[0]
    const parsed = new URL(String(url))
    expect(parsed.searchParams.get('status')).toBe('shortlisted')
    expect(parsed.searchParams.get('min_score')).toBe('55')
    expect(parsed.searchParams.get('limit')).toBe('10')
  })

  it('loads a claim with its supporting, opposing and objection evidence', async () => {
    const claim = makeClaim()
    const supporting = makeSpan()
    const opposing = makeSpan({ id: '55555555-5555-4555-8555-555555555552', locator: 'p. 3' })
    const objection = makeCriticism()
    const fetchMock = stubFetch(() =>
      jsonResponse({ claim, supporting: [supporting], opposing: [opposing], objections: [objection] }),
    )
    const client = createApiClient({ baseUrl: 'http://api.test' })

    const evidence = await client.getClaimEvidence(PROJECT_ID, CLAIM_ID)

    expect(evidence.claim.text).toBe(claim.text)
    expect(evidence.supporting[0].id).toBe(supporting.id)
    expect(evidence.opposing[0].id).toBe(opposing.id)
    expect(evidence.objections[0].taxonomy).toEqual(['BASE', 'STAT'])
    const [url] = fetchMock.mock.calls[0]
    expect(url).toBe(`http://api.test/v1/projects/${PROJECT_ID}/claims/${CLAIM_ID}/evidence`)
  })

  it('surfaces the error envelope as an ApiError', async () => {
    stubFetch(() =>
      jsonResponse(
        {
          code: 'forbidden',
          message: 'actor lacks permission',
          field: null,
          retryable: false,
          trace_id: 'trace-123',
        },
        { status: 403 },
      ),
    )
    const client = createApiClient({ baseUrl: 'http://api.test' })

    const failure = client.listCandidates(PROJECT_ID)

    await expect(failure).rejects.toBeInstanceOf(ApiError)
    await failure.catch((error: ApiError) => {
      expect(error.status).toBe(403)
      expect(error.envelope.code).toBe('forbidden')
      expect(error.envelope.trace_id).toBe('trace-123')
      expect(error.message).toBe('actor lacks permission')
    })
  })

  it('falls back to a generic envelope when the error body is not JSON', async () => {
    stubFetch(() => textResponse('upstream exploded', { status: 502 }))
    const client = createApiClient({ baseUrl: 'http://api.test' })

    await expect(client.listCandidates(PROJECT_ID)).rejects.toMatchObject({
      status: 502,
      envelope: { code: 'http_error', retryable: true, trace_id: null },
    })
  })
})
