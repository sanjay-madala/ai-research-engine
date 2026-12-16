/**
 * Types and fetch functions for the analysis workspace API
 * (docs/contracts/api-contract.md, "Analysis workspace (slice A1)").
 *
 * Reuses the shared client conventions: `ApiClientOptions`, the base URL and
 * the `ApiError` envelope type all come from ./client; field names stay
 * snake_case because the backend serialises Pydantic models with
 * `model_dump(mode="json")`.
 */
import { ApiError, DEFAULT_API_BASE_URL } from './client'
import type { ApiClientOptions } from './client'
import type { ApiErrorEnvelope } from './types'

export const DEFAULT_ANALYSIS_PROJECT_ID = '00000000-0000-4000-8000-000000000000'

export interface DossierSummary {
  rank: number
  forum: string
  title: string
  year: number
  weight: number
  codes: string[]
  snippet: string
}

export interface DossierFacets {
  years: Record<string, number>
  codes: Record<string, number>
}

export interface DossierListResponse {
  items: DossierSummary[]
  next_cursor: string | null
  facets: DossierFacets
}

export interface DossierDetail {
  rank: number
  forum: string
  markdown: string
}

export interface DossierQuery {
  query?: string
  year?: number
  code?: string
  cursor?: string | null
  limit?: number
}

export interface QARequest {
  question: string
  max_context_items?: number
  max_cost_usd?: number
}

export interface QAEvidenceItem {
  rank: number
  forum: string
  title: string
  excerpt: string
}

export interface QAUsage {
  input_tokens: number
  output_tokens: number
  cost_usd: number
}

export type QAStatus = 'answered' | 'evidence_only'

export interface QAResponse {
  status: QAStatus
  answer: string | null
  reason: string | null
  evidence: QAEvidenceItem[]
  usage: QAUsage | null
}

export interface AnalysisApi {
  listDossiers(query?: DossierQuery): Promise<DossierListResponse>
  getDossier(rank: number): Promise<DossierDetail>
  askQuestion(request: QARequest): Promise<QAResponse>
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

export function createAnalysisApi(
  options: ApiClientOptions & { projectId?: string } = {},
): AnalysisApi {
  const baseUrl = normalizeBaseUrl(options.baseUrl ?? DEFAULT_API_BASE_URL)
  const actor = options.actor && options.actor.trim() !== '' ? options.actor : 'secondlook-ui'
  const role = options.role?.trim() || import.meta.env.VITE_ROLE?.trim() || 'reader'
  const projectId =
    options.projectId && options.projectId.trim() !== ''
      ? options.projectId.trim()
      : DEFAULT_ANALYSIS_PROJECT_ID
  const projectPath = `/v1/projects/${encodeURIComponent(projectId)}`
  const fetchImpl: typeof fetch =
    options.fetchImpl ?? ((input, init) => globalThis.fetch(input, init))

  async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
    const response = await fetchImpl(`${baseUrl}${path}`, {
      ...init,
      headers: {
        Accept: 'application/json',
        'X-Actor': actor,
        'X-Role': role,
        ...(init.headers as Record<string, string> | undefined),
      },
    })
    if (!response.ok) {
      throw new ApiError(response.status, await readErrorEnvelope(response))
    }
    return (await response.json()) as T
  }

  return {
    listDossiers(query: DossierQuery = {}) {
      const params = new URLSearchParams()
      if (query.query) params.set('query', query.query)
      if (query.year !== undefined) params.set('year', String(query.year))
      if (query.code) params.set('code', query.code)
      if (query.cursor) params.set('cursor', query.cursor)
      if (query.limit !== undefined) params.set('limit', String(query.limit))
      const search = params.toString()
      return request<DossierListResponse>(`${projectPath}/analysis/dossiers${search ? `?${search}` : ''}`)
    },

    getDossier(rank: number) {
      return request<DossierDetail>(`${projectPath}/analysis/dossiers/${encodeURIComponent(String(rank))}`)
    },

    askQuestion(qa: QARequest) {
      return request<QAResponse>(`${projectPath}/analysis/qa`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(qa),
      })
    },
  }
}
