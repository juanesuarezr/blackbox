import { expect, test } from 'vitest'
import { compare, countTies, findCoverage, findLosses, findOverhead, type Cell, type Metric } from './bench'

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
    needs_human: rate('needs_human'), nondeterministic: rate('nondeterministic'), gave_up: rate('gave_up'),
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
  expect(find(cells, 'completed')).toMatchObject({ result: 'worse', rival: { variant: 'two' } })
  expect(find(cells, 'needs_human')).toMatchObject({ result: 'unclear', rival: { variant: 'one' } })
  expect(find(cells, 'duplicates')).toMatchObject({ result: 'tied' })
  expect(findLosses(compare(cells)).map((c) => c.metric)).toEqual(['completed', 'needs_human'])
})

test('a lower rate wins where lower is better', () => {
  const completed: Fake = { completed: [100, 0.96, 1] }
  const cells = [cell('one', { ...completed, duplicates: [60, 0.5, 0.69] }), cell('blackbox', completed)]
  expect(find(cells, 'duplicates')).toMatchObject({ result: 'better' })
  expect(findLosses(compare(cells))).toEqual([])
})

test('a tie in duplicates is still listed, a tie without any is not', () => {
  const same: Fake = { duplicates: [5, 0.02, 0.11], completed: [50, 0.4, 0.6] }
  expect(findLosses(compare([cell('one', same), cell('blackbox', same)]))).toMatchObject([
    { metric: 'duplicates', result: 'tied' },
  ])
})

test('a cell that BLACKBOX never completed is listed, even if no rival did', () => {
  const none = [cell('one', {}), cell('blackbox', {})]
  expect(findLosses(compare(none))).toMatchObject([{ metric: 'completed', result: 'tied' }])
  expect(findLosses(compare([cell('one', {}), cell('blackbox', {}, { n: 0 })]))).toEqual([])
})

test('giving up is worse than not doing it', () => {
  const cells = [cell('one', {}), cell('blackbox', { gave_up: [100, 0.96, 1] })]
  expect(find(cells, 'gave_up')).toMatchObject({ result: 'worse' })
})

test('ties are told apart by their rate', () => {
  const at = (k: number, scenario: string) => ['one', 'blackbox'].map((v) => cell(v, { completed: [k, 0, 1] }, { scenario }))
  const all = compare([...at(0, 'a'), ...at(100, 'b'), ...at(0, 'c')]).filter((c) => c.metric === 'completed')
  expect(countTies(all)).toEqual([{ rate: 1, count: 1 }, { rate: 0, count: 2 }])
})

test('different scenarios, subcases and empty cells are never compared', () => {
  const own = cell('blackbox', { completed: [50, 0.4, 0.6] })
  const best: Fake = { completed: [100, 0.96, 1] }
  expect(compare([own, cell('one', best, { scenario: 'other' }), cell('one', best, { subcase: 'late' }), cell('one', best, { n: 0 })]).map((c) => c.result)).toEqual(Array(6).fill('none'))
})

test('every harm of BLACKBOX is listed: better than its rivals, without them, or without valid runs', () => {
  const own: Fake = { duplicates: [1, 0, 0.05], false_success: [2, 0, 0.07], nondeterministic: [3, 0.01, 0.08] }
  const rival: Fake = { duplicates: [60, 0.5, 0.69], false_success: [60, 0.5, 0.69] }
  const harms = (cells: Cell[]) => findLosses(compare(cells)).map((c) => c.metric).sort()
  const all = ['duplicates', 'false_success', 'nondeterministic']
  own.completed = rival.completed = [40, 0.31, 0.5]
  expect(harms([cell('one', rival), cell('blackbox', own)])).toEqual(all)
  expect(harms([cell('one', rival, { n: 0 }), cell('blackbox', own)])).toEqual(all)
  expect(harms([cell('blackbox', own)])).toEqual(all)
  expect(harms([cell('one', rival), cell('blackbox', own, { n: 0, harness_errors: 100 })])).toEqual(all)
})

test('the summary says which cells it lacks, and why', () => {
  const cells = [
    cell('one', {}, { mode: 'idempotent' }), cell('blackbox', {}, { mode: 'idempotent' }),
    cell('one', {}, { mode: 'queryable' }), cell('blackbox', {}, { mode: 'queryable', n: 0, harness_errors: 4 }),
    cell('one', {}, { mode: 'opaque', n: 0 }), cell('blackbox', {}, { mode: 'opaque' }),
    cell('one', {}, { scenario: 'other', mode: 'opaque' }),
  ]
  const { total, missing } = findCoverage(cells)
  expect(total).toBe(6)
  expect(missing.map((m) => `${m.scenario} ${m.mode}: ${m.why}`)).toEqual([
    'fake queryable: BLACKBOX has no valid runs, 4 failed because of the benchmark',
    'fake opaque: no rival has valid runs',
    'other idempotent: not in the results',
    'other queryable: not in the results',
    'other opaque: BLACKBOX is not in the results',
  ])
})

test('the overhead is against the cheapest rival, and what was not measured says so', () => {
  const control = (variant: string, p50: number, writes: number | null) =>
    cell(variant, {}, { scenario: 'control', duration_ms: { p50, p95: 9 }, db_writes_p50: writes })
  const costs = findOverhead([control('one', 5, null), control('two', 3, null), control('blackbox', 7, 40)])
  expect(costs.filter((c) => c.mode === 'opaque')).toMatchObject([
    { own: 7, rival: { variant: 'two', value: 3 } },
    { own: 9, rival: { value: 9 } },
    { own: 40, rival: null },
  ])
  expect(costs[0]).toMatchObject({ mode: 'idempotent', own: null, rival: null })
})
