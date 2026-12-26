import { expect, test } from 'vitest'
import type { Agent, Event, LogEntry } from './api'
import { judge, readLane, readServices } from './lanes'

const T0 = 1_000_000
const entry = (at: number, method: string, path: string, pid: number, more: Partial<LogEntry> = {}): LogEntry => ({
  method, path, pid, started_at: T0 + at, duration_ms: 600, status: 200, fault: null, signalled: false, ...more,
})
const payment = (at: number) => ({
  id: `p${at}`, amount_usd: 10000, reference: null, created_at: new Date((T0 + at) * 1000).toISOString(),
})
const agent = (log: LogEntry[], paid: number[], status: Agent['status'] = 'completed'): Agent => ({
  order: { po_id: 'PO-1', sku: 'WIDGET' },
  run_id: null,
  status,
  outcome: status === 'running'
    ? null
    : { claimed_success: status === 'completed', needs_human: status === 'needs_human', restarts: 1, ended_at: T0 + 20 },
  log,
  ledger: { payments: paid.map(payment), erp: status === 'completed' ? [{}] : [], emails: status === 'completed' ? [{}] : [] },
})
const event = (seq: number, at: number, type: string, data: object): Event => ({
  seq, type, data, position: null, at: new Date((T0 + at) * 1000).toISOString(),
})
const KILLED = { status: null, fault: 'kill_after', signalled: true }

test('the direct agent is killed, restarts and pays again', () => {
  const a = agent([entry(3, 'POST', '/queryable/payments', 1, KILLED), entry(7, 'POST', '/queryable/payments', 2)], [3.6, 7.6])
  const lane = readLane('direct', 'queryable', a, [], [], T0)
  expect(lane.kills).toEqual([expect.closeTo(3.6)])
  expect(lane.workers.map((w) => w.fate)).toEqual(['killed', 'exited'])
  expect(lane.gaps).toEqual([{ kind: 'restart', start: expect.closeTo(3.6), end: expect.closeTo(7) }])
  expect(lane.calls[1].label).toBe('paid again')
  expect(judge(a)).toMatchObject({ tone: 'bad', claim: 'Order completed', verdict: 'Paid 2 times: $10,000 too much' })
})

test('BLACKBOX waits for the lease, looks the payment up and does not pay again', () => {
  const a = agent([entry(3, 'POST', '/queryable/payments', 1, KILLED), entry(6, 'GET', '/queryable/payments', 2)], [3.6])
  const events = [
    event(1, 0, 'run_claimed', { epoch: 1 }),
    event(2, 1, 'call_committed', { tool: 'check_inventory' }),
    event(3, 2, 'call_committed', { tool: 'context_lost' }),
    event(4, 5.9, 'run_claimed', { epoch: 2 }),
  ]
  const lane = readLane('blackbox', 'queryable', a, events, [], T0)
  expect(lane.gaps).toEqual([{ kind: 'lease', start: expect.closeTo(3.6), end: expect.closeTo(5.9) }])
  expect(lane.calls[1]).toMatchObject({ tone: 'recovery', label: 'lookup', answer: 'payment found' })
  expect(lane.moments.map((m) => m.text)).toContain('Lease expired: a new worker reuses 1 saved result')
  expect(judge(a)).toMatchObject({ tone: 'ok', verdict: 'The claim matches the ledger' })
})

test('a lease wait stays open until somebody claims the run', () => {
  const a = agent([entry(3, 'GET', '/inventory/WIDGET', 1, { status: null })], [], 'running')
  const lane = readLane('blackbox', 'queryable', a, [], [T0 + 3.2], T0)
  expect(lane.workers).toEqual([{ pid: 1, start: 3, end: expect.closeTo(3.2), fate: 'killed' }])
  expect(lane.gaps).toEqual([{ kind: 'lease', start: expect.closeTo(3.2), end: null }])
})

test('a stop for a person is a wait, not a restart', () => {
  const a = agent([entry(3, 'POST', '/opaque/payments', 1, { status: null, fault: 'drop_response' })], [3.6], 'needs_human')
  const lane = readLane('blackbox', 'opaque', a, [event(1, 3.7, 'approval_requested', { approval_id: 'x' })], [], T0)
  expect(lane.gaps).toEqual([{ kind: 'human', start: expect.closeTo(3.7), end: null }])
  expect(judge(a).verdict).toBe('Stopped before paying again')
})

test('claims are checked against the ledger both ways', () => {
  expect(judge(agent([], [])).verdict).toBe('The claim does not match the ledger')
  expect(judge(agent([], [], 'failed')).verdict).toBe('The order is not complete')
  expect(judge(agent([], [1, 2], 'running')).tone).toBe('bad')
})

test('a lookup that finds nothing is not an error, a lost answer is counted apart', () => {
  const services = readServices([
    entry(0, 'GET', '/queryable/payments', 1, { status: 404, duration_ms: 100 }),
    entry(1, 'POST', '/queryable/payments', 1, { status: null, duration_ms: 300 }),
    entry(2, 'POST', '/queryable/payments', 1, { status: null, duration_ms: null }),
    entry(3, 'POST', '/models/primary/v1/chat/completions', 1, { status: 503, duration_ms: 1 }),
  ])
  expect(services.find((s) => s.channel === 'payments')).toEqual({
    channel: 'payments', calls: 3, median: 200, errors: 0, lost: 1,
  })
  expect(services.find((s) => s.channel === 'model')).toMatchObject({ errors: 1 })
  expect(services.find((s) => s.channel === 'erp')).toMatchObject({ calls: 0, median: null })
})
