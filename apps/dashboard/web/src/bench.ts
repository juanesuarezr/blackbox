/** benchmarks/results/summary.json, as docs/api.md defines it, and how BLACKBOX compares. */

import type { Mode } from './api'

export const OWN = 'blackbox'
export const MODES: Mode[] = ['idempotent', 'queryable', 'opaque']

export const METRICS = {
  completed: { label: 'Completed', better: 'high', hint: 'Exactly one payment, one ERP order and one email.' },
  duplicates: { label: 'Duplicated', better: 'low', hint: 'At least one repeated effect in the ledgers.' },
  false_success: { label: 'False success', better: 'low', hint: 'The agent claimed success and the ledgers disagree.' },
  needs_human: { label: 'Needed a person', better: 'low', hint: 'It stopped and asked.' },
  nondeterministic: {
    label: 'Not deterministic',
    better: 'low',
    hint: 'The replay did not match the journal and the run was abandoned. Only BLACKBOX can fail this way.',
  },
  gave_up: {
    label: 'Gave up',
    better: 'low',
    hint: 'It ended without claiming success and without asking a person: somebody has to notice and finish it.',
  },
} as const
export type Metric = keyof typeof METRICS

export interface Rate {
  k: number
  low: number // Wilson 95%, from 0 to 1
  high: number
}

export interface Percentiles {
  p50: number
  p95: number
}

export interface Cell extends Record<Metric, Rate> {
  scenario: string
  subcase: string | null // null for the whole scenario
  mode: Mode
  variant: string
  n: number // without harness errors
  harness_errors: number
  recovery_ms: (Percentiles & { n: number }) | null
  duration_ms: Percentiles | null
  db_writes_p50: number | null
}

export interface Summary {
  schema_version: 1
  generated_at: string
  publishable: boolean
  unpublishable_reasons: string[]
  runs_per_cell: number
  total_runs: number
  harness_errors: number
  commit: string
  model: string
  environment: Record<string, string>
  disclosures: string[]
  variants: { id: string; name: string; description: string }[]
  cells: Cell[]
}

export interface Comparison {
  metric: Metric
  own: Cell
  rival: Cell | null // the best one, null if none has valid runs
  gap: number // how much better the rate of BLACKBOX is, below 0 if it is worse
  /** unclear: the rates differ but their intervals overlap. none: there is nothing to compare. */
  result: 'worse' | 'unclear' | 'tied' | 'better' | 'none'
}

export const cellKey = (c: Pick<Cell, 'scenario' | 'subcase' | 'mode'>) => `${c.scenario}/${c.subcase ?? ''}/${c.mode}`

export const rate = (cell: Cell, metric: Metric) => cell[metric].k / cell.n

/** Every rate of BLACKBOX against the best rival of its cell. Only the same rate is a tie. */
export function compare(cells: Cell[]): Comparison[] {
  return cells
    .filter((c) => c.variant === OWN)
    .flatMap((own) => {
      const rivals = cells.filter((c) => c.n > 0 && c.variant !== OWN && cellKey(c) === cellKey(own))
      return (Object.keys(METRICS) as Metric[]).map((metric): Comparison => {
        if (!rivals.length || own.n === 0) return { metric, own, rival: rivals[0] ?? null, gap: 0, result: 'none' }
        const sign = METRICS[metric].better === 'high' ? 1 : -1
        const rival = rivals.reduce((a, b) => (sign * (rate(b, metric) - rate(a, metric)) > 0 ? b : a))
        const gap = sign * (rate(own, metric) - rate(rival, metric))
        const [a, b] = [own[metric], rival[metric]]
        const clear = a.low > b.high || b.low > a.high
        return { metric, own, rival, gap, result: gap === 0 ? 'tied' : !clear ? 'unclear' : gap > 0 ? 'better' : 'worse' }
      })
    })
}

const HARMS: Metric[] = ['duplicates', 'false_success', 'nondeterministic']

const neverCompleted = ({ metric, own }: Comparison) => metric === 'completed' && own.n > 0 && own.completed.k === 0

/** What BLACKBOX has to answer for: every rate below the best rival, every harm it did, and every cell
 *  it never completed, whatever the rivals did. */
export function findLosses(comparisons: Comparison[]): Comparison[] {
  return comparisons
    .filter((c) => c.gap < 0 || neverCompleted(c) || (HARMS.includes(c.metric) && c.own[c.metric].k > 0))
    .sort((a, b) => a.gap - b.gap)
}

/** How many ties there are at each rate, the highest first: all succeeding is not all failing. */
export function countTies(comparisons: Comparison[]): { rate: number; count: number }[] {
  const counts = new Map<number, number>()
  for (const { result, own, metric } of comparisons) {
    if (result === 'tied') counts.set(rate(own, metric), (counts.get(rate(own, metric)) ?? 0) + 1)
  }
  return [...counts].map(([rate, count]) => ({ rate, count })).sort((a, b) => b.rate - a.rate)
}

/** Scenarios with a provider, without subcases, and why some have no comparison. */
export function findCoverage(cells: Cell[]) {
  const scenarios = [...new Set(cells.map((c) => c.scenario))]
  const missing = scenarios.flatMap((scenario) =>
    MODES.flatMap((mode) => {
      const mine = cells.filter((c) => c.subcase === null && c.scenario === scenario && c.mode === mode)
      const own = mine.find((c) => c.variant === OWN)
      const why = !mine.length
        ? 'not in the results'
        : !own
          ? 'BLACKBOX is not in the results'
          : own.n === 0
            ? `BLACKBOX has no valid runs, ${own.harness_errors} failed because of the benchmark`
            : mine.some((c) => c.variant !== OWN && c.n > 0)
              ? null
              : 'no rival has valid runs'
      return why ? [{ scenario, mode, why }] : []
    }),
  )
  return { total: scenarios.length * MODES.length, missing }
}

const COSTS = {
  p50: { label: 'Whole run, median', unit: 'ms', of: (c: Cell) => c.duration_ms?.p50 },
  p95: { label: 'Whole run, 95th percentile', unit: 'ms', of: (c: Cell) => c.duration_ms?.p95 },
  writes: { label: 'Database writes, median', unit: 'writes', of: (c: Cell) => c.db_writes_p50 },
} as const

export interface Overhead {
  mode: Mode
  label: string
  unit: 'ms' | 'writes'
  own: number | null
  rival: { variant: string; value: number } | null // the lowest one
}

/** What BLACKBOX costs without faults, against the cheapest rival. Null where it was not measured. */
export function findOverhead(cells: Cell[]): Overhead[] {
  const control = cells.filter((c) => c.scenario === 'control' && c.subcase === null)
  return MODES.flatMap((mode) =>
    Object.values(COSTS).map(({ label, unit, of }) => {
      const mine = control.filter((c) => c.mode === mode).map((c) => ({ variant: c.variant, value: of(c) ?? null }))
      const rivals = mine.filter((c): c is { variant: string; value: number } => c.variant !== OWN && c.value !== null)
      return {
        mode,
        label,
        unit,
        own: mine.find((c) => c.variant === OWN)?.value ?? null,
        rival: rivals.length ? rivals.reduce((a, b) => (b.value < a.value ? b : a)) : null,
      }
    }),
  )
}
