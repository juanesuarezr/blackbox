/** benchmarks/results/summary.json, as docs/api.md defines it, and how BLACKBOX compares. */

import type { Mode } from './api'

export const OWN = 'blackbox'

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
  rival: Cell // the best one
  result: 'worse' | 'tied' | 'better'
  clear: boolean // the intervals do not overlap
}

export const cellKey = (c: Pick<Cell, 'scenario' | 'subcase' | 'mode'>) => `${c.scenario}/${c.subcase ?? ''}/${c.mode}`

export const rate = (cell: Cell, metric: Metric) => cell[metric].k / cell.n

/** Every rate of BLACKBOX against the best rival of its cell. Only the same rate is a tie. */
export function compare(cells: Cell[]): Comparison[] {
  const measured = cells.filter((c) => c.n > 0)
  return measured
    .filter((c) => c.variant === OWN)
    .flatMap((own) => {
      const rivals = measured.filter((c) => c.variant !== OWN && cellKey(c) === cellKey(own))
      if (!rivals.length) return []
      return (Object.keys(METRICS) as Metric[]).map((metric): Comparison => {
        const sign = METRICS[metric].better === 'high' ? 1 : -1
        const rival = rivals.reduce((a, b) => (sign * (rate(b, metric) - rate(a, metric)) > 0 ? b : a))
        const lead = sign * (rate(own, metric) - rate(rival, metric))
        const [a, b] = [own[metric], rival[metric]]
        return {
          metric,
          own,
          rival,
          result: lead > 0 ? 'better' : lead < 0 ? 'worse' : 'tied',
          clear: a.low > b.high || b.low > a.high,
        }
      })
    })
}

/** What BLACKBOX has to answer for, largest first: worse than a rival, or a harm that nobody avoided. */
export function findLosses(comparisons: Comparison[]): Comparison[] {
  const harm = (c: Comparison) =>
    c.result !== 'better' && c.own[c.metric].k > 0 && ['duplicates', 'false_success', 'nondeterministic'].includes(c.metric)
  const gap = (c: Comparison) => Math.abs(rate(c.own, c.metric) - rate(c.rival, c.metric))
  return comparisons.filter((c) => c.result === 'worse' || harm(c)).sort((a, b) => gap(b) - gap(a))
}
