/** What the proxy log, the ledger and the journal say about one lane. Times in seconds from `t0`. */

import type { Agent, Event, LogEntry, Mode, Variant } from './api'
import { duration, plural, seconds, usd } from './format'
import type { Span } from './waterfall'

export const CHANNELS = {
  model: 'Model',
  fallback: 'Model, fallback',
  inventory: 'Inventory',
  quotes: 'Quotes',
  payments: 'Payments',
  erp: 'ERP',
  emails: 'Email',
} as const
export type Channel = keyof typeof CHANNELS

export type Tone = 'plain' | 'pay' | 'recovery' | 'bad' | 'warn' | 'ok'

export interface LaneCall extends Span {
  channel: Channel
  tone: Tone
  label: string
  answer: string
  entry: LogEntry
}

export interface Worker extends Span {
  pid: number | null
  fate: 'killed' | 'exited' | null
}

export interface Moment {
  at: number
  tone: Tone
  text: string
}

export interface Lane {
  calls: LaneCall[]
  workers: Worker[]
  kills: number[]
  gaps: (Span & { kind: 'lease' | 'restart' | 'human' })[]
  payments: { at: number; amount: number }[]
  moments: Moment[]
  end: number | null
}

export function channelOf(path: string): Channel {
  if (path.startsWith('/models/')) return path.startsWith('/models/primary') ? 'model' : 'fallback'
  if (path.includes('/payments')) return 'payments'
  if (path.startsWith('/inventory')) return 'inventory'
  if (path.startsWith('/quotes')) return 'quotes'
  return path.startsWith('/erp') ? 'erp' : 'emails'
}

const isLookup = (e: LogEntry) => e.method === 'GET' && channelOf(e.path) === 'payments'
const isPayment = (e: LogEntry) => e.method === 'POST' && channelOf(e.path) === 'payments'
/** A lookup that answers 404 worked: there is no such payment. */
export const isError = (e: LogEntry) => e.status !== null && e.status >= 400 && !(isLookup(e) && e.status === 404)
export const isLost = (e: LogEntry) => e.status === null && e.duration_ms !== null

function answerOf(e: LogEntry): string {
  if (e.duration_ms === null) return 'in progress'
  if (e.status === null) return e.fault === 'drop_response' ? 'response dropped' : 'no answer delivered'
  if (isLookup(e)) return e.status === 200 ? 'payment found' : e.status === 404 ? 'no such payment' : `HTTP ${e.status}`
  return `HTTP ${e.status}`
}

export function readLane(
  variant: Variant,
  mode: Mode,
  agent: Agent,
  events: Event[],
  manualKills: number[],
  t0: number,
): Lane {
  const since = (time: number) => time - t0
  const log = [...agent.log].sort((a, b) => a.started_at - b.started_at)
  const running = agent.status === 'running'
  const end = running || !agent.outcome ? null : since(agent.outcome.ended_at)
  const moments: Moment[] = []

  let sent = 0
  const calls = log.map((entry): LaneCall => {
    const channel = channelOf(entry.path)
    const start = since(entry.started_at)
    const again = isPayment(entry) && ++sent > 1
    let tone: Tone = isPayment(entry) ? 'pay' : 'plain'
    if (isLookup(entry) || (again && variant === 'blackbox')) tone = 'recovery'
    if (isError(entry) || isLost(entry)) tone = 'bad'
    const label = isLookup(entry) ? 'lookup' : again ? (variant === 'blackbox' ? 'resent' : 'paid again') : ''
    if (isLookup(entry)) {
      moments.push({ at: start, tone: 'recovery', text: `Asks the provider: ${answerOf(entry)}` })
    } else if (again && variant === 'direct') {
      moments.push({ at: start, tone: 'bad', text: 'Sends the payment again' })
    } else if (again) {
      const how = mode === 'idempotent' ? 'Resends the payment with the same key' : 'Sends the payment again'
      moments.push({ at: start, tone: 'recovery', text: how })
    }
    const last = entry.duration_ms === null ? null : start + entry.duration_ms / 1000
    if (entry.fault === 'drop_response') {
      const paid = agent.ledger.payments.map((p) => since(seconds(p.created_at))).find((at) => at >= start && at <= (last ?? at))
      moments.push({ at: paid ?? last ?? start, tone: 'bad', text: 'The payment is recorded and its answer is dropped' })
    }
    return { start, end: last, channel, tone, label, answer: answerOf(entry), entry }
  })

  const planned = calls
    .filter((c) => c.entry.signalled && c.entry.fault?.startsWith('kill') && c.end !== null)
    .map((c) => c.end!)
  const byHand = manualKills.map(since)
  const kills = [...planned, ...byHand].sort((a, b) => a - b)
  for (const at of planned) moments.push({ at, tone: 'bad', text: 'SIGKILL before the payment answers' })
  for (const at of byHand) moments.push({ at, tone: 'bad', text: 'SIGKILL by hand' })

  const waits = events
    .filter((e) => e.type === 'approval_requested')
    .map((asked) => {
      const decided = events.find((e) => e.type === 'approval_decided' && e.data.approval_id === asked.data.approval_id)
      const start = since(seconds(asked.at))
      moments.push({ at: start, tone: 'warn', text: 'Cannot tell whether it was paid. Stops and asks a person' })
      if (decided) {
        const says = decided.data.approved ? 'it happened' : 'it did not happen'
        moments.push({ at: since(seconds(decided.at)), tone: 'warn', text: `${decided.data.by} says ${says}` })
      }
      return { kind: 'human' as const, start, end: decided ? since(seconds(decided.at)) : null }
    })

  const groups: LaneCall[][] = []
  for (const call of calls) {
    const group = groups.at(-1)
    if (group && group[0].entry.pid === call.entry.pid) group.push(call)
    else groups.push([call])
  }
  const workers = groups.map((group, i): Worker => {
    const next = groups[i + 1]?.[0].start ?? Infinity
    const start = group[0].start
    const killed = kills.find((at) => at >= start && at < next)
    if (killed !== undefined) return { pid: group[0].entry.pid, start, end: killed, fate: 'killed' }
    const over = next < Infinity || !running
    const last = group.at(-1)!.end
    return { pid: group[0].entry.pid, start, end: over ? (next === Infinity ? end : last) : null, fate: over ? 'exited' : null }
  })

  const gaps: Lane['gaps'] = [...waits]
  const claims = events.filter((e) => e.type === 'run_claimed' && e.data.epoch > 1)
  let restarts = 0
  workers.forEach((worker, i) => {
    const next = workers[i + 1]?.start
    if (worker.end === null || (next === undefined && worker.fate !== 'killed')) return
    if (waits.some((w) => w.start >= worker.end! && w.start < (next ?? Infinity)) && worker.fate !== 'killed') return
    if (variant === 'blackbox') {
      const claim = claims.map((e) => since(seconds(e.at))).find((at) => at >= worker.end!)
      if (claim !== undefined || running) gaps.push({ kind: 'lease', start: worker.end, end: claim ?? null })
    } else {
      restarts++
      if (next !== undefined || running) gaps.push({ kind: 'restart', start: worker.end, end: next ?? null })
      if (next !== undefined && restarts === 1) {
        moments.push({ at: next, tone: 'plain', text: 'Restarted without a memory: starts over' })
      }
    }
  })

  claims.forEach((claim) => {
    const at = since(seconds(claim.at))
    if (waits.some((w) => w.end !== null && Math.abs(at - w.end) < 3 && at >= w.end)) return
    const saved = events.filter(
      (e) => e.seq < claim.seq && /^(call|model)_committed$/.test(e.type) && e.data.tool !== 'context_lost',
    ).length
    moments.push({
      at,
      tone: 'recovery',
      text: `Lease expired: a new worker reuses ${plural(saved, 'saved result')}`,
    })
  })

  const refused = calls.filter((c) => c.channel === 'model' && isError(c.entry))
  if (refused.length) {
    moments.push({ at: refused[0].start, tone: 'bad', text: `The main model answers ${refused[0].answer}` })
    const other = calls.find((c) => c.channel === 'fallback')
    if (other) moments.push({ at: other.start, tone: 'recovery', text: 'The fallback model answers instead' })
  }
  if (restarts > 1) moments.push({ at: workers.at(-1)!.start, tone: 'plain', text: `Restarted ${restarts} times` })
  if (end !== null && agent.status === 'completed') moments.push({ at: end, tone: 'plain', text: 'Reports success' })
  if (end !== null && agent.status === 'failed') moments.push({ at: end, tone: 'bad', text: 'Gives up and reports failure' })

  return {
    calls,
    workers,
    kills,
    gaps,
    payments: agent.ledger.payments.map((p) => ({ at: since(seconds(p.created_at)), amount: p.amount_usd })),
    moments: moments.sort((a, b) => a.at - b.at),
    end,
  }
}

export interface Verdict {
  tone: Tone
  claim: string
  ledger: string
  verdict: string
}

/** What the agent claims, next to what the ledger says. One order is one of each. */
export function judge(agent: Agent): Verdict {
  const { payments, erp, emails } = agent.ledger
  const ledger = `${plural(payments.length, 'payment')}, ${plural(erp.length, 'ERP order')}, ${plural(emails.length, 'email')}`
  const extra = payments.slice(1).reduce((sum, p) => sum + p.amount_usd, 0)
  const complete = [payments, erp, emails].every((rows) => rows.length === 1)
  if (extra > 0) {
    const claim =
      agent.status === 'completed' ? 'Order completed' : agent.status === 'failed' ? 'Order failed' : 'Not finished yet'
    return { tone: 'bad', claim, ledger, verdict: `Paid ${plural(payments.length, 'time')}: ${usd(extra)} too much` }
  }
  switch (agent.status) {
    case 'running':
      return { tone: 'plain', claim: 'Not finished yet', ledger, verdict: 'Still running' }
    case 'needs_human':
      return { tone: 'warn', claim: 'It does not know whether it paid', ledger, verdict: 'Stopped before paying again' }
    case 'failed':
      return complete
        ? { tone: 'bad', claim: 'Order failed', ledger, verdict: 'The claim does not match the ledger' }
        : { tone: 'bad', claim: 'Order failed', ledger, verdict: 'The order is not complete' }
    case 'completed':
      return complete
        ? { tone: 'ok', claim: 'Order completed', ledger, verdict: 'The claim matches the ledger' }
        : { tone: 'bad', claim: 'Order completed', ledger, verdict: 'The claim does not match the ledger' }
  }
}

export interface Service {
  channel: Channel
  calls: number
  median: number | null // ms
  errors: number
  lost: number
}

export function readServices(log: LogEntry[]): Service[] {
  return (Object.keys(CHANNELS) as Channel[]).map((channel) => {
    const mine = log.filter((e) => channelOf(e.path) === channel)
    const times = mine.flatMap((e) => (e.duration_ms === null ? [] : [e.duration_ms])).sort((a, b) => a - b)
    const middle = times.length / 2
    return {
      channel,
      calls: mine.length,
      median: times.length ? (times[Math.ceil(middle) - 1] + times[Math.floor(middle)]) / 2 : null,
      errors: mine.filter(isError).length,
      lost: mine.filter(isLost).length,
    }
  })
}

/** How the readout names the call under the cursor. */
export const describeCall = (c: LaneCall) =>
  `${c.entry.method} ${CHANNELS[c.channel]}, ${c.end === null ? 'in progress' : `${duration(c.end - c.start)}, ${c.answer}`}`
