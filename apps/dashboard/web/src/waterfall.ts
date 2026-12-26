/** Geometry of the time charts. Times are in seconds, on any origin. */

export interface Span {
  start: number
  end: number | null // null while in progress
}

export interface Bar {
  x: number
  width: number
}

export const MIN_WIDTH = 2

/** One bar per span, in the same order. A span in progress reaches the right edge. */
export function layout(
  spans: Span[],
  width: number,
  domain: [number, number] = [
    Math.min(...spans.map((s) => s.start)),
    Math.max(...spans.map((s) => s.end ?? s.start)),
  ],
): Bar[] {
  const [from, to] = domain
  const scale = to > from ? width / (to - from) : 0
  return spans.map(({ start, end }) => {
    const x = (start - from) * scale
    const right = end === null ? width : (end - from) * scale
    const wide = Math.max(MIN_WIDTH, right - x)
    return { x: Math.max(0, Math.min(x, width - wide)), width: wide }
  })
}

/** A row for each span, so that spans which overlap in time never share one. */
export function stack(spans: Span[]): number[] {
  const free: number[] = []
  return spans.map(({ start, end }) => {
    let row = free.findIndex((until) => until <= start)
    if (row < 0) row = free.length
    free[row] = end ?? Infinity
    return row
  })
}

export interface Fold {
  from: number
  to: number
}

const FOLD_OVER = 8
const FOLDED = 1

/** Stretches where nothing starts or ends, such as minutes waiting for a person. */
export function findFolds(moments: number[]): Fold[] {
  const sorted = [...moments].sort((a, b) => a - b)
  return sorted
    .slice(1)
    .map((to, i) => ({ from: sorted[i], to }))
    .filter(({ from, to }) => to - from > FOLD_OVER)
}

/** An axis from 0 to `end` on which each fold takes as much room as one second. */
export function timeline(width: number, end: number, folds: Fold[] = []) {
  const squeeze = (t: number) =>
    folds.reduce((sum, { from, to }) => {
      const inside = Math.min(Math.max(t - from, 0), to - from)
      return sum - inside + (inside / (to - from)) * FOLDED
    }, t)
  const unsqueeze = (s: number) => {
    let t = s
    for (const { from, to } of folds) {
      if (t <= from) break
      t = t < from + FOLDED ? from + ((t - from) / FOLDED) * (to - from) : t + (to - from) - FOLDED
    }
    return t
  }
  const domain: [number, number] = [0, squeeze(end)]
  const pxPerSecond = width / domain[1]
  const step = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600].find((s) => s * pxPerSecond >= 64)
  const ticks: number[] = []
  if (step) {
    let from = 0
    for (const stop of [...folds, { from: end, to: end }]) {
      for (let i = Math.ceil(from / step); i * step <= stop.from; i++) ticks.push(+(i * step).toFixed(1))
      from = stop.to
    }
  }
  const cuts = folds.map(({ from, to }) => ({ x: (squeeze(from) + FOLDED / 2) * pxPerSecond, seconds: to - from }))
  return {
    ticks,
    cuts,
    /** Whether the text of a tick has room, away from the edge and from the name of a cut. */
    hasRoom: (x: number) => x < width - 24 && cuts.every((cut) => Math.abs(cut.x - x) > 56),
    x: (t: number) => squeeze(t) * pxPerSecond,
    timeAt: (x: number) => unsqueeze(x / pxPerSecond),
    bars: (spans: Span[]) =>
      layout(
        spans.map((s) => ({ start: squeeze(s.start), end: s.end === null ? null : squeeze(s.end) })),
        width,
        domain,
      ),
  }
}

export type Timeline = ReturnType<typeof timeline>
