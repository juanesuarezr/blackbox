import { expect, test } from 'vitest'
import type { Event } from './api'
import { answersTo, readQuestion } from './answers'

let seq = 0
const event = (type: string, data: object, position = 8): Event => ({ seq: ++seq, type, position, data, at: '2026-01-01T00:00:00Z' })
const asks = (kind: string, business_key: string | null) => event('approval_requested', { approval_id: 'x', kind, business_key, tool: 't' })
const read = (asked: Event, ...before: Event[]) => {
  const question = readQuestion(asked, [...before, asked])
  return [question.about, answersTo(question)[1].means]
}

test('what "no" does depends on the key and on the policy of that call', () => {
  const allow = event('policy_decided', { decision: 'allow' })
  const deny = event('policy_decided', { decision: 'deny' })
  expect(read(asks('unknown', 'k'), allow)).toEqual(['unknown', 'BLACKBOX sends the call again.'])
  expect(read(asks('unknown', 'k'))).toEqual(['unknown', 'BLACKBOX sends the call again, unless a policy stops it.'])
  expect(read(asks('unknown', 'k'), deny)[0]).toBe('denied')
  expect(read(asks('unknown', 'k'), deny)[1]).toContain('not sent again')
  expect(read(asks('unknown', null), allow)[0]).toBe('conflict')
  expect(read(asks('unknown', null), allow)[1]).toContain('Nothing is sent')
  expect(read(asks('policy', null))[0]).toBe('policy')
})

test('a person who rejected the call denies its resend too, but not that of another call', () => {
  const ask = event('policy_decided', { decision: 'require_approval' })
  const rejected = (position: number) => event('approval_decided', { kind: 'policy', approved: false }, position)
  expect(read(asks('unknown', 'k'), ask, rejected(8))[0]).toBe('denied')
  expect(read(asks('unknown', 'k'), ask, rejected(9))[0]).toBe('unknown')
})
