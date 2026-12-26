import { expect, test } from 'vitest'
import { recordedPath } from './api'

test('a request finds the file that record.mjs saved', () => {
  expect(recordedPath('/api/demo/opaque-kill')).toBe('/api/demo/opaque-kill.json')
  expect(recordedPath('/api/runs?limit=100')).toBe('/api/runs.json')
  expect(recordedPath('/api/runs/abc/state?seq=12')).toBe('/api/runs/abc/state-12.json')
})
