import { useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError } from '../api/client'
import type { AnalysisApi, QAResponse } from '../api/analysis'
import { ErrorPanel } from '../components/ErrorPanel'

type QAState =
  | { kind: 'idle' }
  | { kind: 'loading' }
  | { kind: 'error'; error: unknown }
  | { kind: 'ready'; data: QAResponse }

export interface QAPanelProps {
  api: AnalysisApi
}

/**
 * Ask a question over the analysis corpus. The backend answers with either
 * generated text or evidence only; when it has no answer the panel shows the
 * evidence and the reason, never invented text.
 */
export function QAPanel({ api }: QAPanelProps) {
  const [question, setQuestion] = useState('')
  const [state, setState] = useState<QAState>({ kind: 'idle' })

  const trimmed = question.trim()

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (trimmed === '' || state.kind === 'loading') return
    setState({ kind: 'loading' })
    try {
      const data = await api.askQuestion({ question: trimmed, max_context_items: 8 })
      setState({ kind: 'ready', data })
    } catch (error) {
      setState({ kind: 'error', error })
    }
  }

  return (
    <section className="qa-panel" data-testid="qa-panel" aria-labelledby="qa-heading">
      <h2 id="qa-heading">Ask the corpus</h2>
      <form className="qa-form" onSubmit={submit}>
        <label className="qa-form__label" htmlFor="qa-question">
          Question
        </label>
        <div className="qa-form__row">
          <input
            id="qa-question"
            data-testid="qa-question-input"
            className="input"
            type="text"
            value={question}
            placeholder="e.g. Which dossiers dispute the calibration claim?"
            onChange={(event) => setQuestion(event.target.value)}
          />
          <button
            type="submit"
            data-testid="qa-submit"
            className="button"
            disabled={trimmed === '' || state.kind === 'loading'}
          >
            {state.kind === 'loading' ? 'Asking…' : 'Ask'}
          </button>
        </div>
      </form>

      {state.kind === 'loading' && (
        <p className="loading" role="status">
          Searching the corpus…
        </p>
      )}

      {state.kind === 'error' && (
        <>
          {!(state.error instanceof ApiError) && (
            <p className="notice" role="status">
              The analysis API is unavailable. Check that the backend is running, then ask again.
            </p>
          )}
          <ErrorPanel error={state.error} />
        </>
      )}

      {state.kind === 'ready' && <QAResult response={state.data} />}
    </section>
  )
}

function QAResult({ response }: { response: QAResponse }) {
  return (
    <div className="qa-result">
      {response.status === 'answered' &&
        (response.answer !== null ? (
          <div className="qa-answer" data-testid="qa-answer">
            {response.answer}
          </div>
        ) : (
          <p className="muted">The API reported an answer but returned no answer text.</p>
        ))}

      {response.status === 'evidence_only' && (
        <div className="qa-evidence-only">
          <p className="notice" data-testid="qa-status-evidence_only">
            No generated answer is available, so here is the supporting evidence.
            {response.reason !== null && (
              <>
                {' '}
                Reason: <code>{response.reason}</code>
              </>
            )}
          </p>
        </div>
      )}

      {response.evidence.length > 0 && (
        <ul className="qa-evidence-list" aria-label="Supporting dossiers">
          {response.evidence.map((item) => (
            <li key={item.rank} className="qa-evidence" data-testid={`qa-evidence-${item.rank}`}>
              <h3 className="qa-evidence__title">{item.title}</h3>
              <p className="qa-evidence__meta">
                Rank {item.rank} · {item.forum}
              </p>
              <blockquote className="qa-evidence__excerpt">{item.excerpt}</blockquote>
            </li>
          ))}
        </ul>
      )}

      {response.usage !== null && (
        <p className="muted qa-usage">
          {response.usage.input_tokens} input tokens · {response.usage.output_tokens} output
          tokens · ${response.usage.cost_usd.toFixed(4)}
        </p>
      )}
    </div>
  )
}
