import { useState, type FormEvent } from 'react'
import { ApiError, request, type Approval, type Json } from './api'
import { pretty, usd } from './format'
import { Icon, Notice } from './ui'

export interface Question {
  id: string
  kind: 'policy' | 'unknown'
  tool: string
  key: string | null
  args: Json
  reason: string
}

const ANSWERS = {
  unknown: [
    {
      title: 'It happened',
      means: 'BLACKBOX saves the result below as the answer of the call and goes on. It is not sent again.',
      risk: 'If it did not happen, the supplier is never paid and the run ends as if it had been.',
      action: 'Record that it happened',
    },
    {
      title: 'It did not happen',
      means: 'BLACKBOX sends the call again.',
      risk: 'If it did happen, it happens twice.',
      action: 'Send it again',
    },
  ],
  policy: [
    { title: 'Approve', means: 'The call is sent.', risk: 'It takes effect outside, and BLACKBOX cannot undo it.', action: 'Approve the call' },
    { title: 'Reject', means: 'The call is never sent, and the agent gets a denial.', risk: 'The agent may not be able to finish.', action: 'Reject the call' },
  ],
}

/** `ledger` is the row that the demo knows, null if it has none, undefined outside of the demo. */
export function Decision({ question, ledger }: { question: Question; ledger?: Json }) {
  const [answer, setAnswer] = useState<0 | 1 | null>(null)
  const [name, setName] = useState('')
  const [note, setNote] = useState('')
  const [result, setResult] = useState(ledger ? pretty(ledger) : '')
  const [problem, setProblem] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const unknown = question.kind === 'unknown'
  const needsResult = unknown && answer === 0
  const amount = (question.args as { amount_usd?: number } | null)?.amount_usd

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (answer === null) return setProblem('Choose an answer first.')
    let parsed: Json | undefined
    if (needsResult) {
      try {
        parsed = JSON.parse(result)
      } catch {
        return setProblem('The result is not valid JSON.')
      }
      if (parsed === null) return setProblem('The result cannot be null.')
    }
    setSending(true)
    setProblem(null)
    try {
      await request(`/api/approvals/${question.id}`, { approved: answer === 0, approved_by: name, note, result: parsed })
      return // the journal tells the page, which takes this form away
    } catch (error) {
      if (!(error instanceof ApiError)) throw error
      if (error.status === 409) return setProblem('Somebody already decided this. Nothing was changed by your answer.')
      if (error.status !== 0 && error.status !== 503) setProblem(`Not saved: ${error.message}`)
      else setProblem(await readBack(question.id, setProblem))
    }
    setSending(false)
  }

  return (
    <form className="decision" onSubmit={submit} aria-labelledby={`q-${question.id}`}>
      <header>
        <Icon name="person" />
        <div>
          <h3 id={`q-${question.id}`}>
            {unknown ? 'Did this call happen?' : 'Allow this call?'}{' '}
            <span className="code">{question.tool}</span>
            {amount !== undefined && usd(amount)}
          </h3>
          <p>
            BLACKBOX stopped: {question.reason.replace(/\.$/, '')}.{' '}
            {unknown && 'Check with the provider before you answer. BLACKBOX cannot check it for you.'}
          </p>
          {question.key && <p className="code faint">{question.key}</p>}
        </div>
      </header>
      <fieldset className="answers" disabled={sending}>
        <legend className="sr">Your answer</legend>
        {ANSWERS[question.kind].map((option, i) => (
          <label key={option.title}>
            <input type="radio" name={`answer-${question.id}`} checked={answer === i} onChange={() => setAnswer(i as 0 | 1)} />
            <span>
              <strong>{option.title}</strong>
              <span>{option.means}</span>
              <span className="risk">
                <Icon name="alert" /> Risk: {option.risk}
              </span>
            </span>
          </label>
        ))}
      </fieldset>
      {needsResult && (
        <label className="field">
          <span>Result that the agent receives (JSON)</span>
          <textarea rows={8} value={result} onChange={(e) => setResult(e.target.value)} spellCheck={false} required disabled={sending} />
          <span className="hint">
            {ledger
              ? "Filled in from this demo's ledger, which only the demo can see. In real use, copy it from the provider."
              : ledger === null
                ? "This demo's ledger shows no such payment, so there is nothing to fill in."
                : 'Copy it from the provider. The demo agent needs its "id".'}
          </span>
        </label>
      )}
      <div className="fields">
        <label className="field">
          <span>Your name</span>
          <input value={name} onChange={(e) => setName(e.target.value)} required pattern=".*\S.*" maxLength={200} autoComplete="name" disabled={sending} />
          <span className="hint">Saved as typed. Nobody verifies it.</span>
        </label>
        <label className="field">
          <span>Note (optional)</span>
          <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={10000} disabled={sending} />
          <span className="hint">For example, how you checked.</span>
        </label>
        <button type="submit" className="primary" disabled={sending || answer === null}>
          {sending ? 'Saving' : answer === null ? 'Choose an answer' : ANSWERS[question.kind][answer].action}
        </button>
      </div>
      {problem && <Notice tone="bad" title={problem} />}
    </form>
  )
}

/** After a lost answer the decision may have been saved, so read it before anybody repeats it. */
async function readBack(id: string, say: (text: string) => void): Promise<string> {
  say('The answer was lost, so it may have been saved. Checking.')
  for (;;) {
    try {
      const mine = (await request<Approval[]>('/api/approvals?limit=1000')).find((a) => a.id === id)
      return mine && mine.approved === null
        ? 'It was not saved. You can send it again.'
        : `It is saved, decided by ${mine?.decided_by ?? 'somebody'}.`
    } catch {
      await new Promise((resolve) => setTimeout(resolve, 2000))
    }
  }
}
