import { expect, test } from 'vitest'
import { decodeId, usd } from './format'

test('a malformed address is shown as it is', () => {
  expect(decodeId('a%2Fb')).toBe('a/b')
  expect(decodeId('%E0%A4%A')).toBe('%E0%A4%A')
})

test('money keeps every digit it was sent with', () => {
  expect(usd('12345678901234567890')).toBe('$12,345,678,901,234,567,890')
  expect(usd('0.00000012')).toBe('$0.00000012')
  expect(usd(10000)).toBe('$10,000')
})
