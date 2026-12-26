import { expect, test } from 'vitest'
import { compare, findLosses, type Cell, type Metric } from './bench'

// FAKE numbers, invented to test the logic. They describe no run of anything.
type Fake = Partial<Record<Metric, [k: number, low: number, high: number]>>
const cell = (variant: string, fake: Fake, more: Partial<Cell> = {}): Cell => {
  const rate = (metric: Metric) => {
    const [k, low, high] = fake[metric] ?? [0, 0, 0.04]
    return { k, low, high }
  }
  return {
    scenario: 'fake', variant, subcase: null, mode: 'opaque', n: 100, harness_errors: 0,
    completed: rate('completed'), duplicates: rate('duplicates'), false_success: rate('false_success'),
    needs_human: rate('needs_human'), nondeterministic: rate('nondeterministic'),
    recovery_ms: null, duration_ms: null, db_writes_p50: null, ...more,
  }
}
const find = (cells: Cell[], metric: Metric) => compare(cells).find((c) => c.metric === metric)

test('BLACKBOX is compared with the best rival, whatever they are and however many', () => {
  const cells = [
    cell('one', { completed: [10, 0.05, 0.17] }),
    cell('two', { completed: [90, 0.83, 0.94] }),
    cell('three', { completed: [45, 0.36, 0.55], needs_human: [9, 0.05, 0.16] }),
    cell('blackbox', { completed: [40, 0.31, 0.5], needs_human: [2, 0.005, 0.07] }),
  ]
  expect(find(cells, 'completed')).toMatchObject({ result: 'worse', clear: true, rival: { variant: 'two' } })
  expect(find(cells, 'needs_human')).toMatchObject({ result: 'worse', clear: false, rival: { variant: 'one' } })
  expect(find(cells, 'duplicates')).toMatchObject({ result: 'tied', clear: false })
  expect(findLosses(compare(cells)).map((c) => c.metric)).toEqual(['completed', 'needs_human'])
})

test('a lower rate wins where lower is better', () => {
  const cells = [cell('one', { duplicates: [60, 0.5, 0.69] }), cell('blackbox', {})]
  expect(find(cells, 'duplicates')).toMatchObject({ result: 'better', clear: true })
  expect(findLosses(compare(cells))).toEqual([])
})

test('a tie in duplicates is still listed, a tie without any is not', () => {
  const same: Fake = { duplicates: [5, 0.02, 0.11], completed: [50, 0.4, 0.6] }
  expect(findLosses(compare([cell('one', same), cell('blackbox', same)]))).toMatchObject([
    { metric: 'duplicates', result: 'tied' },
  ])
})

test('different scenarios, subcases and empty cells are never compared', () => {
  const own = cell('blackbox', { completed: [50, 0.4, 0.6] })
  const best: Fake = { completed: [100, 0.96, 1] }
  expect(compare([own, cell('one', best, { scenario: 'other' }), cell('one', best, { subcase: 'late' }), cell('one', best, { n: 0 })])).toEqual([])
})
