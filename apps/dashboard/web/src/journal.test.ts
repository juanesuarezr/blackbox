import { expect, test } from 'vitest'
import type { Call, Event } from './api'
import { pieces, sayEvent } from './journal'

const at = (s: number) => new Date(s * 1000).toISOString()
const event = (seq: number, s: number, type: string, data: object = {}, position: number | null = 8): Event => ({
  seq, type, position, data, at: at(s),
})
const call = (more: Partial<Call>) => ({ position: 8, started_at: at(10), ended_at: null, ...more }) as Call

test('a call is cut where its status changed', () => {
  const events = [
    event(1, 10, 'policy_decided'),
    event(2, 11, 'call_started'),
    event(3, 12, 'call_started', {}, 9), // another call
    event(4, 14, 'call_unknown'),
    event(5, 14, 'approval_requested', { kind: 'unknown' }),
  ]
  expect(pieces(call({}), events)).toEqual([
    { start: 10, end: 11, status: 'PENDING' },
    { start: 11, end: 14, status: 'STARTED' },
    { start: 14, end: null, status: 'NEEDS_HUMAN' },
  ])
})

test('a call that a person confirmed ends there', () => {
  const events = [event(1, 10, 'approval_requested', { kind: 'unknown' }), event(2, 20, 'approval_decided')]
  expect(pieces(call({ ended_at: at(20) }), events)).toEqual([{ start: 10, end: 20, status: 'NEEDS_HUMAN' }])
})

test('an instant step keeps its only piece', () => {
  expect(pieces(call({ ended_at: at(10) }), [])).toEqual([{ start: 10, end: 10, status: 'PENDING' }])
})

test('an event type of a newer engine is named, not hidden', () => {
  expect(sayEvent(event(1, 0, 'something_new')).text).toBe('something_new')
})
