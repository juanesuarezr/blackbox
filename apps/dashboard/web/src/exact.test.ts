import { expect, test } from 'vitest'
import { findLossy, parseExact } from './exact'
import { pretty } from './format'

test('only numbers that a double changes are lossy', () => {
  const text = '{"a": 12345678901234567890, "b": 10000.0, "c": -0.10, "d": 1e3, "e": 9007199254740993, "f": 1e999, "g": 0.0, "h": 1e-7}'
  expect(findLossy(text)).toEqual(['12345678901234567890', '9007199254740993', '1e999'])
  expect(findLossy('{"12345678901234567890": "say \\"12345678901234567890\\""}')).toEqual([])
})

test('a number that would be rounded is shown as it was sent', () => {
  const value = parseExact('{"id": 12345678901234567890, "text": "#0", "n": [1.5]}')
  expect(value).toMatchObject({ text: '#0', n: [1.5] })
  expect(pretty(value)).toContain('"id": 12345678901234567890,')
})
