/** What the events of a run mean, in words and as pieces of a bar. */

import { isConflict } from './answers'
import type { Approval, Call, Event } from './api'
import { plural, seconds, usd } from './format'
import type { Tone } from './lanes'

const STATUS_AFTER: Record<string, string> = {
  call_started: 'STARTED',
  call_unknown: 'UNKNOWN',
}

export interface Piece {
  start: number
  end: number | null
  status: string
}

/** The life of one call, cut where its status changed. `events` stop at the moment shown. */
export function pieces(call: Call, events: Event[]): Piece[] {
  const last = call.ended_at === null ? null : seconds(call.ended_at)
  const out: Piece[] = [{ start: seconds(call.started_at), end: last, status: 'PENDING' }]
  for (const event of events) {
    if (event.position !== call.position) continue
    let status = STATUS_AFTER[event.type]
    if (event.type === 'approval_requested') status = event.data.kind === 'unknown' ? 'NEEDS_HUMAN' : 'WAITING_APPROVAL'
    if (event.type === 'approval_decided' && call.ended_at !== event.at) status = event.data.business_key ? 'CLEARED' : 'PENDING'
    if (!status) continue
    const at = seconds(event.at)
    out.at(-1)!.end = at
    out.push({ start: at, end: last, status })
  }
  return out.filter((p) => out.length === 1 || p.end === null || p.end > p.start)
}

export function sayEvent({ type, data }: Event): { text: string; tone: Tone } {
  const plain = (text: string) => ({ text, tone: 'plain' as Tone })
  switch (type) {
    case 'run_created':
      return plain(`Run created for the agent ${data.agent}`)
    case 'run_claimed':
      return data.epoch > 1
        ? { text: `Worker ${data.epoch} takes the run over (${data.owner})`, tone: 'recovery' }
        : plain(`Worker 1 takes the run (${data.owner})`)
    case 'run_finished':
      if (data.status === 'WAITING_OPERATION') return { text: 'The run pauses: another run holds the key of this call', tone: 'warn' }
      return {
        text: data.error ? `${data.status}: ${data.error}` : `The run ends as ${data.status}`,
        tone: data.status === 'COMPLETED' ? 'ok' : data.error ? 'bad' : 'plain',
      }
    case 'policy_decided':
      return {
        text: `Policy: ${data.decision}, ${data.rule ? `rule ${data.rule}: ` : ''}${data.reason}`,
        tone: data.decision === 'allow' ? 'plain' : 'warn',
      }
    case 'call_started':
      return plain('Intention saved')
    case 'call_unknown':
      return { text: `Outcome unknown: ${data.error}`, tone: 'warn' }
    case 'call_committed':
      return data.source === 'lookup'
        ? { text: 'Found by asking the provider. Result adopted, not sent again', tone: 'recovery' }
        : data.source === 'operation'
          ? { text: 'Already recorded for this key. Result reused', tone: 'recovery' }
          : plain('Result saved')
    case 'call_failed':
      return { text: `Failed: ${data.error}`, tone: 'bad' }
    case 'call_denied':
      return { text: `Denied: ${data.reason}`, tone: 'bad' }
    case 'call_conflict':
      return { text: `Key already used with other arguments by run ${data.other_run}`, tone: 'bad' }
    case 'model_fallback':
      return { text: `${data.provider} failed (${data.reason}). Tries the next provider`, tone: 'warn' }
    case 'model_committed':
      return plain(
        `${data.model} via ${data.provider}` +
          (data.input_tokens === null ? ', tokens not reported' : `, ${plural(data.input_tokens + data.output_tokens, 'token')}`),
      )
    case 'approval_requested':
      return { text: `Stops for a person: ${data.reason}`, tone: 'warn' }
    case 'approval_decided': {
      const answers = isConflict(data as Approval)
        ? ['use a result', 'let the call fail']
        : data.kind === 'unknown'
          ? ['it happened', 'it did not happen']
          : ['approved', 'rejected']
      return { text: `${data.by}: ${answers[data.approved ? 0 : 1]}${data.note ? ` (${data.note})` : ''}`, tone: 'warn' }
    }
    default:
      return plain(type)
  }
}

/** Tokens that model providers reported, and how many answers came without them. */
export function readUsage(events: Event[]): { tokens: number; unreported: number } {
  const answers = events.filter(
    // An HTTP error is no answer, so nobody expects tokens for it.
    ({ type, data }) => type === 'model_committed' || (type === 'model_fallback' && !/^HTTP \d/.test(data.reason)),
  )
  const known = answers.filter((e) => e.data.input_tokens !== null)
  return {
    tokens: known.reduce((sum, e) => sum + e.data.input_tokens + e.data.output_tokens, 0),
    unreported: answers.length - known.length,
  }
}

export function sayTokens({ tokens, unreported }: ReturnType<typeof readUsage>): string {
  if (!unreported) return tokens.toLocaleString('en-US')
  return tokens ? `${tokens.toLocaleString('en-US')}, and ${plural(unreported, 'answer')} did not report them` : 'not reported'
}

/** The engine saves a cost of 0 both for an answer without tokens and for a provider without a price. */
export function sayCost(cost: string, { tokens, unreported }: ReturnType<typeof readUsage>): string {
  if (unreported) return Number(cost) ? `at least ${usd(cost)}` : 'unknown, tokens not reported'
  return tokens && !Number(cost) ? '$0, at a price of $0' : usd(cost)
}
