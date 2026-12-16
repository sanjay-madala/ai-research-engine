import type {
  ApiErrorEnvelope,
  CandidateListResponse,
  CandidateQuery,
  ClaimEvidenceResponse,
} from './types'

export const DEFAULT_API_BASE_URL = 'http://localhost:8000'

export interface ApiClientOptions {
  baseUrl?: string
  actor?: string
  role?: string
  fetchImpl?: typeof fetch
}

/** HTTP failure carrying the machine-readable ErrorEnvelope from the API. */
export class ApiError extends Error {
  readonly status: number
  readonly envelope: ApiErrorEnvelope

  constructor(status: number, envelope: ApiErrorEnvelope) {
    super(envelope.message)
    this.name = 'ApiError'
    this.status = status
    this.envelope = envelope
  }
}

export interface ApiClient {
  listCandidates(projectId: string, query?: CandidateQuery): Promise<CandidateListResponse>
  getClaimEvidence(projectId: string, claimId: string): Promise<ClaimEvidenceResponse>
}

/** True when the API denied the request with 403 (spec §15). */
export function isForbidden(error: unknown): error is ApiError {
  return error instanceof ApiError && error.status === 403
}

function normalizeBaseUrl(baseUrl: string): string {
  return baseUrl.replace(/\/+$/, '')
}

function fallbackEnvelope(status: number): ApiErrorEnvelope {
  return {
    code: 'http_error',
    message: `Request failed with status ${status}`,
    field: null,
    retryable: status === 429 || status >= 500,
    trace_id: null,
  }
}

async function readErrorEnvelope(response: Response): Promise<ApiErrorEnvelope> {
  const fallback = fallbackEnvelope(response.status)
  try {
    const body = (await response.json()) as Partial<ApiErrorEnvelope> | null
    if (body === null || typeof body !== 'object') {
      return fallback
    }
    return {
      code: typeof body.code === 'string' ? body.code : fallback.code,
      message: typeof body.message === 'string' ? body.message : fallback.message,
      field: typeof body.field === 'string' ? body.field : null,
      retryable: typeof body.retryable === 'boolean' ? body.retryable : fallback.retryable,
      trace_id: typeof body.trace_id === 'string' ? body.trace_id : null,
    }
  } catch {
    return fallback
  }
}

export function apiBaseUrlFromEnv(): string {
  const value = import.meta.env.VITE_API_BASE_URL
  return value && value.trim() !== '' ? value : DEFAULT_API_BASE_URL
}

export function createApiClient(options: ApiClientOptions = {}): ApiClient {
  const baseUrl = normalizeBaseUrl(options.baseUrl ?? DEFAULT_API_BASE_URL)
  const actor = options.actor && options.actor.trim() !== '' ? options.actor : 'secondlook-ui'
  const role = options.role && options.role.trim() !== '' ? options.role : 'reader'
  const fetchImpl: typeof fetch =
    options.fetchImpl ?? ((input, init) => globalThis.fetch(input, init))

  async function request<T>(path: string): Promise<T> {
    const response = await fetchImpl(`${baseUrl}${path}`, {
      headers: {
        Accept: 'application/json',
        'X-Actor': actor,
        'X-Role': role,
      },
    })
    if (!response.ok) {
      throw new ApiError(response.status, await readErrorEnvelope(response))
    }
    return (await response.json()) as T
  }

  return {
    listCandidates(projectId: string, query: CandidateQuery = {}) {
      const params = new URLSearchParams()
      if (query.status) params.set('status', query.status)
      if (query.strategy) params.set('strategy', query.strategy)
      if (query.min_score !== undefined) params.set('min_score', String(query.min_score))
      if (query.snapshot_id) params.set('snapshot_id', query.snapshot_id)
      if (query.cursor) params.set('cursor', query.cursor)
      if (query.limit !== undefined) params.set('limit', String(query.limit))
      const search = params.toString()
      return request<CandidateListResponse>(
        `/v1/projects/${encodeURIComponent(projectId)}/candidates${search ? `?${search}` : ''}`,
      )
    },

    getClaimEvidence(projectId: string, claimId: string) {
      return request<ClaimEvidenceResponse>(
        `/v1/projects/${encodeURIComponent(projectId)}/claims/${encodeURIComponent(claimId)}/evidence`,
      )
    },
  }
}
