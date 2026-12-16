import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createAnalysisApi, DEFAULT_ANALYSIS_PROJECT_ID } from '../../api/analysis'
import type { QAResponse } from '../../api/analysis'
import { jsonResponse, stubFetch } from '../../test/fixtures'
import { QAPanel } from '../QAPanel'

function analysisClient() {
  return createAnalysisApi({ baseUrl: 'http://api.test' })
}

function makeAnswered(overrides: Partial<QAResponse> = {}): QAResponse {
  return {
    status: 'answered',
    answer: 'Dossier 1 [1] reports calibration holds after recalibration.',
    reason: null,
    evidence: [
      { rank: 1, forum: 'ICLR', title: 'Calibrated forecasts', excerpt: 'Calibration holds.' },
    ],
    usage: { input_tokens: 1200, output_tokens: 90, cost_usd: 0.0021 },
    ...overrides,
  }
}

function makeEvidenceOnly(overrides: Partial<QAResponse> = {}): QAResponse {
  return {
    status: 'evidence_only',
    answer: null,
    reason: 'model_gateway_unavailable',
    evidence: [
      { rank: 1, forum: 'ICLR', title: 'Calibrated forecasts', excerpt: 'Calibration holds.' },
      { rank: 4, forum: 'NeurIPS', title: 'Sensor drift revisited', excerpt: 'Drift explains part.' },
    ],
    usage: null,
    ...overrides,
  }
}

async function ask(question: string) {
  fireEvent.change(screen.getByTestId('qa-question-input'), { target: { value: question } })
  fireEvent.click(screen.getByTestId('qa-submit'))
}

describe('QAPanel', () => {
  it('posts the question and renders the answer when the API answers', async () => {
    const fetchMock = stubFetch(() => jsonResponse(makeAnswered()))
    render(<QAPanel api={analysisClient()} />)

    await ask('Does calibration hold after recalibration?')

    expect(await screen.findByTestId('qa-answer')).toHaveTextContent(
      'Dossier 1 [1] reports calibration holds after recalibration.',
    )
    const [url, init] = fetchMock.mock.calls[0]
    expect(new URL(String(url)).pathname).toBe(`/v1/projects/${DEFAULT_ANALYSIS_PROJECT_ID}/analysis/qa`)
    expect(init?.method).toBe('POST')
    expect(JSON.parse(String(init?.body))).toMatchObject({
      question: 'Does calibration hold after recalibration?',
    })
  })

  it('renders the evidence-only status, reason and evidence cards without an answer', async () => {
    stubFetch(() => jsonResponse(makeEvidenceOnly()))
    render(<QAPanel api={analysisClient()} />)

    await ask('Does calibration hold after recalibration?')

    const status = await screen.findByTestId('qa-status-evidence_only')
    expect(status).toHaveTextContent('model_gateway_unavailable')

    const first = screen.getByTestId('qa-evidence-1')
    expect(within(first).getByText('Calibrated forecasts')).toBeInTheDocument()
    expect(within(first).getByText('Calibration holds.')).toBeInTheDocument()
    expect(screen.getByTestId('qa-evidence-4')).toHaveTextContent('Sensor drift revisited')
    expect(screen.queryByTestId('qa-answer')).not.toBeInTheDocument()
  })

  it('never shows a fabricated answer when the answered payload has no answer text', async () => {
    stubFetch(() => jsonResponse(makeAnswered({ answer: null })))
    render(<QAPanel api={analysisClient()} />)

    await ask('Does calibration hold after recalibration?')

    expect(await screen.findByText(/returned no answer text/i)).toBeInTheDocument()
    expect(screen.queryByTestId('qa-answer')).not.toBeInTheDocument()
  })

  it('does not call the API for an empty question', async () => {
    const fetchMock = stubFetch(() => jsonResponse(makeAnswered()))
    render(<QAPanel api={analysisClient()} />)

    expect(screen.getByTestId('qa-submit')).toBeDisabled()
    fireEvent.change(screen.getByTestId('qa-question-input'), { target: { value: '   ' } })
    fireEvent.click(screen.getByTestId('qa-submit'))

    await waitFor(() => expect(fetchMock).not.toHaveBeenCalled())
  })

  it('shows the API error envelope and lets the question be retried', async () => {
    let calls = 0
    stubFetch(() => {
      calls += 1
      if (calls === 1) {
        return jsonResponse(
          {
            code: 'budget_conflict',
            message: 'ledger ceiling exceeded',
            field: null,
            retryable: false,
            trace_id: 'trace-qa',
          },
          { status: 409 },
        )
      }
      return jsonResponse(makeAnswered())
    })
    render(<QAPanel api={analysisClient()} />)

    await ask('Does calibration hold after recalibration?')

    expect(await screen.findByText(/ledger ceiling exceeded/i)).toBeInTheDocument()
    expect(screen.getByText(/budget_conflict/)).toBeInTheDocument()

    fireEvent.click(screen.getByTestId('qa-submit'))

    expect(await screen.findByTestId('qa-answer')).toBeInTheDocument()
    expect(calls).toBe(2)
  })
})
