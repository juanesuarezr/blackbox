import { useEffect, useRef, useState, type FormEvent } from 'react'
import { answersTo, ASKS, type Question } from './answers'
import { ApiError, request, type Approval, type Json } from './api'
import { findLossy } from './exact'
import { pretty, usd } from './format'
import { Icon, Notice } from './ui'

/** `ledger` is the row that the demo knows, null if it has none, undefined outside of the demo. */
export function Decision({ question, ledger }: { question: Question; ledger?: Json }) {
  const [answer, setAnswer] = useState<0 | 1 | null>(null)
  const [name, setName] = useState('')
  const [note, setNote] = useState('')
  const [edited, setEdited] = useState<string | null>(null) // the ledger may arrive after this form
  const result = edited ?? (ledger ? pretty(ledger) : '')
  const [problem, setProblem] = useState<string | null>(null)
  const [state, setState] = useState<'open' | 'sending' | 'saved' | 'decided'>('open')
  const closed = state !== 'open'
  const form = useRef<HTMLFormElement>(null)
  const button = useRef<HTMLButtonElement>(null)
  const { about } = question
  const answers = answersTo(question)
  const needsResult = about !== 'policy' && answer === 0
  const amount = (question.args as { amount_usd?: Json } | null)?.amount_usd

  // A disabled button loses the focus, and an answered form goes away.
  useEffect(() => {
    if (state === 'open' && problem) button.current?.focus()
    if (state === 'saved' || state === 'decided') form.current?.closest<HTMLElement>('.lane, .detail')?.focus({ preventScroll: true })
  }, [state, problem])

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
      const [lossy] = findLossy(result)
      if (lossy) return setProblem(`The number ${lossy} would be rounded to ${Number(lossy)}. Send it as a string: "${lossy}".`)
    }
    setState('sending')
    setProblem(null)
    try {
      await request(`/api/approvals/${question.id}`, { approved: answer === 0, approved_by: name, note, result: parsed })
      return setState('saved') // the journal tells the page, which takes this form away
    } catch (error) {
      if (!(error instanceof ApiError)) throw error
      if (error.status === 409) {
        setProblem('Somebody already decided this. Nothing was changed by your answer.')
        return setState('decided')
      }
      if (error.status === 0 || error.status === 503) {
        setProblem('The answer was lost, so it may have been saved. Checking.')
        const by = await readBack(question.id)
        setProblem(by === null ? 'It was not saved. You can send it again.' : `It is saved, decided by ${by}.`)
        return setState(by === null ? 'open' : 'decided')
      }
      setProblem(`Not saved: ${error.message}`)
      setState('open')
    }
  }

  return (
    <form ref={form} className="decision" onSubmit={submit} aria-labelledby={`q-${question.id}`}>
      <header>
        <Icon name="person" />
        <div>
          <h3 id={`q-${question.id}`}>
            {ASKS[about]}{' '}
            <span className="code">{question.tool}</span>
            {(typeof amount === 'number' || (typeof amount === 'string' && Number.isFinite(Number(amount)))) && usd(amount)}
          </h3>
          <p>
            BLACKBOX stopped: {question.reason.replace(/\.$/, '')}.{' '}
            {(about === 'unknown' || about === 'denied') && 'Check with the provider before you answer: BLACKBOX could not find out.'}
          </p>
          {question.key && <p className="code faint">{question.key}</p>}
        </div>
      </header>
      <fieldset className="answers" disabled={closed}>
        <legend className="sr">Your answer</legend>
        {answers.map((option, i) => (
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
          <textarea rows={8} value={result} onChange={(e) => setEdited(e.target.value)} spellCheck={false} required disabled={closed} />
          <span className="hint">
            {edited !== null
              ? 'As you typed it. It has to look like what the tool returns.'
              : ledger
                ? "Filled in from this demo's ledger, which only the demo can see. In real use, copy it from the provider."
                : ledger === null
                  ? "This demo's ledger has no record of this call, so there is nothing to fill in."
                  : 'Copy it from the provider. It has to look like what the tool returns.'}
          </span>
        </label>
      )}
      <div className="fields">
        <label className="field">
          <span>Your name</span>
          <input value={name} onChange={(e) => setName(e.target.value)} required pattern=".*\S.*" maxLength={200} autoComplete="name" disabled={closed} />
          <span className="hint">Saved as typed. Nobody verifies it.</span>
        </label>
        <label className="field">
          <span>Note (optional)</span>
          <input value={note} onChange={(e) => setNote(e.target.value)} maxLength={10000} disabled={closed} />
          <span className="hint">For example, how you checked.</span>
        </label>
        <button ref={button} type="submit" className="primary" disabled={closed || answer === null}>
          {state === 'sending' ? 'Saving' : closed ? 'Answered' : answer === null ? 'Choose an answer' : answers[answer].action}
        </button>
      </div>
      {problem && <Notice tone="bad" title={problem} />}
      {state === 'saved' && <p role="status">Saved. This form closes once the journal shows it.</p>}
    </form>
  )
}

/** After a lost answer the decision may have been saved, so read it before anybody repeats it. */
async function readBack(id: string): Promise<string | null> {
  for (;;) {
    try {
      const mine = (await request<Approval[]>('/api/approvals?limit=1000')).find((a) => a.id === id)
      return mine && mine.approved === null ? null : (mine?.decided_by ?? 'somebody')
    } catch {
      await new Promise((resolve) => setTimeout(resolve, 2000))
    }
  }
}
