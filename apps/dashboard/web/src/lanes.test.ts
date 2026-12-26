import { expect, test } from 'vitest'
import type { Agent, Event, LogEntry } from './api'
import { isAnswered, judge, nextPoll, readLane, readServices } from './lanes'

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
  expect(lane.calls[1].label).toBe('sent again')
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
  expect(judge(a).verdict).toBe('Stopped instead of sending it again')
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

test('polling goes on while a request is open, because it can still add a payment', () => {
  const open = agent([entry(3, 'POST', '/idempotent/payments', 1, { duration_ms: null, status: null })], [], 'failed')
  const done = agent([entry(3, 'POST', '/idempotent/payments', 1)], [3.6])
  expect(nextPoll({ agents: { direct: open, blackbox: done } })).toBe(250)
  expect(judge(open).verdict).toContain('may change')
  expect(nextPoll({ agents: { direct: done, blackbox: agent([], [], 'needs_human') } })).toBe(700)
  expect(nextPoll({ agents: { direct: done, blackbox: done } })).toBeNull()
})

test('restarts are counted, not processes', () => {
  const texts = (a: Agent) => readLane('direct', 'opaque', a, [], [], T0).moments.map((m) => m.text)
  const log = [1, 2, 3].map((pid) => entry(pid * 3, 'GET', '/inventory/WIDGET', pid))
  expect(texts(agent(log, []))).toContain('Restarted 2 times')
  expect(texts(agent(log.slice(0, 2), [])).join()).not.toMatch(/Restarted \d/)
  const unseen = agent(log, [])
  unseen.outcome!.exit_codes = [-9, -9, -9, 0] // one died before any request
  expect(texts(unseen)).toContain('Restarted 3 times')
})

test('the claim after an answer is a continuation, however late, and the next one is not', () => {
  const asked = event(2, 6, 'approval_requested', { approval_id: 'x', kind: 'unknown', business_key: 'k', tool: 'pay_supplier' })
  const decided = event(3, 60, 'approval_decided', { approval_id: 'x', kind: 'unknown', business_key: 'k', approved: true, by: 'Ana' })
  const log = [entry(3, 'POST', '/opaque/payments', 1, KILLED), entry(90, 'GET', '/inventory/WIDGET', 2)]
  const waiting = agent(log.slice(0, 1), [3.6], 'needs_human')
  const events = [event(1, 5.9, 'run_claimed', { epoch: 2 }), asked, decided]
  expect(isAnswered(waiting, events.slice(0, 2))).toBe(false)
  expect(judge(waiting, events).verdict).toBe('Answered, waiting to continue')
  const more = [...events, event(4, 89, 'run_claimed', { epoch: 3 }), event(5, 95, 'run_claimed', { epoch: 4 })]
  const lane = readLane('blackbox', 'opaque', agent(log, [3.6], 'running'), more, [], T0)
  expect(lane.moments.filter((m) => m.tone === 'recovery').map((m) => m.text.split(':')[0])).toEqual(['Lease expired', 'Continues after the pause', 'Lease expired'])
  expect(lane.gaps.filter((g) => g.kind === 'lease')).toEqual([{ kind: 'lease', start: expect.closeTo(3.6), end: expect.closeTo(5.9) }])
})

test('a dropped answer is told once it is dropped, not when the request arrives', () => {
  const at = (more: Partial<LogEntry>, paid: number[]) =>
    readLane('direct', 'opaque', agent([entry(3, 'POST', '/opaque/payments', 1, { status: null, fault: 'drop_response', ...more })], paid, 'running'), [], [], T0).moments
  expect(at({ duration_ms: null }, [])).toEqual([])
  expect(at({}, [3.5])).toMatchObject([{ at: expect.closeTo(3.5), text: 'The payment is recorded and its answer is dropped' }])
})

test('a run that is not deterministic is a failure of BLACKBOX, from the journal or the outcome', () => {
  const failed = agent([], [1], 'failed')
  const ended = [event(9, 9, 'run_finished', { status: 'NONDETERMINISTIC' })]
  expect(judge(failed, ended)).toMatchObject({ tone: 'bad', verdict: expect.stringContaining('BLACKBOX failed') })
  expect(judge({ ...failed, outcome: { ...failed.outcome!, nondeterministic: true } }).verdict).toContain('BLACKBOX failed')
  expect(judge(agent([], [1, 2], 'failed'), ended).verdict).toMatch(/^Paid 2 times.*BLACKBOX failed/)
})
