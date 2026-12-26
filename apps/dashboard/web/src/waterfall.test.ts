import { expect, test } from 'vitest'
import { findFolds, layout, stack, timeline } from './waterfall'

test('no spans, no bars', () => {
  expect(layout([], 100)).toEqual([])
})

test('a span in progress reaches the edge', () => {
  const [done, open] = layout([{ start: 0, end: 10 }, { start: 4, end: null }], 100)
  expect(done).toEqual({ x: 0, width: 100 })
  expect(open).toEqual({ x: 40, width: 60 })
  expect(layout([{ start: 5, end: null }], 100)).toEqual([{ x: 0, width: 100 }])
})

test('a span of 0 ms is at least 2 px wide and stays inside', () => {
  const bars = layout([{ start: 0, end: 10 }, { start: 5, end: 5 }, { start: 10, end: 10 }], 100)
  expect(bars[1]).toEqual({ x: 50, width: 2 })
  expect(bars[2]).toEqual({ x: 98, width: 2 })
})

test('the order of the input is kept', () => {
  const bars = layout([{ start: 8, end: 9 }, { start: 0, end: 1 }, { start: 4, end: 10 }], 100)
  expect(bars.map((b) => b.x)).toEqual([80, 0, 40])
})

test('spans that overlap get different rows, and free rows are reused', () => {
  expect(
    stack([{ start: 0, end: 3 }, { start: 1, end: 2 }, { start: 2, end: 4 }, { start: 5, end: null }]),
  ).toEqual([0, 1, 1, 0])
})

test('only long silences are folded', () => {
  expect(findFolds([5, 0, 65, 60])).toEqual([{ from: 5, to: 60 }])
  expect(findFolds([0, 5, 10])).toEqual([])
})

test('a fold shrinks the silence and nothing else', () => {
  const line = timeline(110, 65, [{ from: 5, to: 60 }]) // 5 s, a fold as wide as 1 s, 5 s
  expect(line.x(5)).toBeCloseTo(50)
  expect(line.x(60)).toBeCloseTo(60)
  expect(line.x(65)).toBeCloseTo(110)
  for (const t of [0, 3, 5, 30, 60, 64]) expect(line.timeAt(line.x(t))).toBeCloseTo(t)
  expect(line.bars([{ start: 60, end: 62 }, { start: 60, end: null }])).toEqual([
    { x: expect.closeTo(60), width: expect.closeTo(20) },
    { x: expect.closeTo(60), width: expect.closeTo(50) },
  ])
  expect(line.ticks.every((t) => t <= 5 || t >= 60)).toBe(true)
})
