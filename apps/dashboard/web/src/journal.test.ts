import { expect, test } from 'vitest'
import type { Call, Event } from './api'
import { pieces, readUsage, sayCost, sayEvent, sayTokens } from './journal'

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
  const events = [event(1, 10, 'approval_requested', { kind: 'unknown' }), event(2, 20, 'approval_decided', { business_key: 'k' })]
  expect(pieces(call({ ended_at: at(20) }), events)).toEqual([{ start: 10, end: 20, status: 'NEEDS_HUMAN' }])
})

test('an instant step keeps its only piece', () => {
  expect(pieces(call({ ended_at: at(10) }), [])).toEqual([{ start: 10, end: 10, status: 'PENDING' }])
})

test('an event type of a newer engine is named, not hidden', () => {
  expect(sayEvent(event(1, 0, 'something_new')).text).toBe('something_new')
})

test('only an answer about an operation clears it', () => {
  const after = (business_key: string | null) => pieces(call({}), [event(1, 10, 'approval_requested', {}), event(2, 20, 'approval_decided', { business_key })]).at(-1)!.status
  expect(after('k')).toBe('CLEARED')
  expect(after(null)).toBe('PENDING')
})

test('events say what the journal knows and no more', () => {
  const say = (type: string, data: object) => sayEvent(event(1, 0, type, data)).text
  expect(say('call_started', {})).toBe('Intention saved')
  expect(say('run_finished', { status: 'WAITING_OPERATION', error: null })).toContain('pauses')
  const no = { by: 'Ana', approved: false }
  expect(say('approval_decided', { ...no, kind: 'unknown', business_key: 'k' })).toBe('Ana: it did not happen')
  expect(say('approval_decided', { ...no, kind: 'unknown', business_key: null })).toBe('Ana: let the call fail')
  expect(say('approval_decided', { ...no, kind: 'policy', business_key: null })).toBe('Ana: rejected')
})

test('tokens that were not reported are not zero, and neither is their cost', () => {
  const answer = (input_tokens: number | null, type = 'model_committed', reason = '') =>
    event(1, 0, type, { input_tokens, output_tokens: input_tokens, reason })
  const say = (cost: string, ...events: Event[]) => [sayTokens(readUsage(events)), sayCost(cost, readUsage(events))]
  expect(say('0')).toEqual(['0', '$0'])
  expect(say('0', answer(null))).toEqual(['not reported', 'unknown, tokens not reported'])
  expect(say('0.5', answer(5), answer(null, 'model_fallback', 'timeout'))).toEqual(['10, and 1 answer did not report them', 'at least $0.5'])
  expect(say('0', answer(5), answer(null, 'model_fallback', 'HTTP 503'))).toEqual(['10', '$0, at a price of $0'])
})
