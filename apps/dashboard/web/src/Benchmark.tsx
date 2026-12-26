import { useState } from 'react'
import { usePoll } from './api'
import {
  cellKey,
  compare,
  countTies,
  findCoverage,
  findLosses,
  findOverhead,
  METRICS,
  MODES,
  OWN,
  rate,
  type Cell,
  type Comparison,
  type Metric,
  type Overhead,
  type Summary,
} from './bench'
import { dateTime, duration, plural } from './format'
import { Choice, Mark, Notice, Waiting } from './ui'

const words = (name: string) => name.replaceAll('_', ' ')
const nameOf = (c: Pick<Cell, 'scenario' | 'subcase'>) => words(c.scenario) + (c.subcase ? `, ${words(c.subcase)}` : '')
const percent = (value: number) => `${(value * 100).toFixed(value === 0 || value === 1 ? 0 : 1)}%`
type Names = Record<string, string>

export function Benchmark() {
  const { data, error } = usePoll<Summary>('/api/benchmark', () => null)
  if (error?.status === 404) return <Missing />
  if (!data) return <Waiting what="the benchmark" error={error} />
  if (data.schema_version !== 1) {
    return <Notice tone="bad" title={`This page reads version 1 of the results, and these are version ${data.schema_version}`} />
  }
  return <Results summary={data} />
}

const Missing = () => (
  <div className="empty">
    <h1>No benchmark results yet</h1>
    <p>
      This server has no results file, so there is nothing to show. Once the benchmark has run, this page lists first where
      BLACKBOX does worse, and then every rate with its 95% interval.
    </p>
    <pre tabIndex={0}>uv run blackbox-bench --runs 100 --out benchmarks/results/full.jsonl</pre>
  </div>
)

function Results({ summary }: { summary: Summary }) {
  const { cells, variants } = summary
  const comparisons = compare(cells)
  const names: Names = Object.fromEntries(variants.map((v) => [v.id, v.name]))
  return (
    <>
      <div className="title">
        <h1>Benchmark</h1>
        <p className="hint">
          {summary.total_runs.toLocaleString('en-US')} runs, {summary.runs_per_cell} per cell, {dateTime(summary.generated_at)}, commit{' '}
          <span className="code">{summary.commit.slice(0, 10)}</span>.{' '}
          <a href="#disclosures" onClick={(e) => (e.preventDefault(), document.getElementById('disclosures')?.scrollIntoView())}>
            What to know before you trust this
          </a>
        </p>
      </div>
      {!summary.publishable && (
        <Notice tone="warn" title="Not publishable">
          {summary.unpublishable_reasons.join('. ')}.
        </Notice>
      )}
      {summary.harness_errors > 0 && (
        <Notice tone="bad" title={`${plural(summary.harness_errors, 'run')} failed because of the benchmark itself`}>
          They are left out of every rate, and counted in their cells below.
        </Notice>
      )}
      <Losses losses={findLosses(comparisons)} overhead={findOverhead(cells)} names={names} />
      <Balance comparisons={comparisons.filter((c) => c.own.subcase === null)} coverage={findCoverage(cells)} />
      <div className="intro">
        <section aria-labelledby="disclosures">
          <h2 id="disclosures">Read this with the results</h2>
          <ul className="disclosures">
            <li>The model is {summary.model}.</li>
            {summary.disclosures.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </section>
        <section aria-labelledby="agents">
          <h2 id="agents">The {variants.length} agents</h2>
          <dl className="agents">
            {variants.map((v) => (
              <div key={v.id}>
                <dt>{v.name}</dt>
                <dd>{v.description}</dd>
              </div>
            ))}
          </dl>
        </section>
      </div>
      <Rates cells={cells} comparisons={comparisons} variants={variants} names={names} />
      <Times cells={cells} names={names} />
      <section aria-labelledby="environment">
        <h2 id="environment">Environment</h2>
        <dl className="facts">
          {Object.entries(summary.environment).map(([name, value]) => (
            <div key={name}>
              <dt>{words(name)}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      </section>
    </>
  )
}

function Losses({ losses, overhead, names }: { losses: Comparison[]; overhead: Overhead[]; names: Names }) {
  const higher = overhead.filter((o) => o.own !== null && o.rival && o.own > o.rival.value)
  const unknown = overhead.filter((o) => o.own === null || !o.rival)
  const show = (value: number, unit: Overhead['unit']) => (unit === 'ms' ? duration(value / 1000) : value.toLocaleString('en-US'))
  return (
    <section aria-labelledby="losses">
      <h2 id="losses">Where BLACKBOX does worse</h2>
      <h3>Rates</h3>
      <p className="hint">
        Every rate worse than the best rival, even if the difference is not clear, and every duplicate, false success or lost replay of
        BLACKBOX and every scenario it never completed, even if no rival did better. The worst first.
      </p>
      {losses.length === 0 ? (
        <p>None in these results.</p>
      ) : (
        <div className="scroll" tabIndex={0} role="group" aria-label="Rates where BLACKBOX does worse, table">
          <table>
            <thead>
              <tr>
                <th>Scenario</th>
                <th>Provider</th>
                <th>Rate</th>
                <th>BLACKBOX</th>
                <th>Best rival</th>
                <th>Compared</th>
              </tr>
            </thead>
            <tbody>
              {losses.map((c) => (
                <tr key={cellKey(c.own) + c.metric}>
                  <td>{nameOf(c.own)}</td>
                  <td>{c.own.mode}</td>
                  <td>{METRICS[c.metric].label}</td>
                  <td>
                    <Interval cell={c.own} metric={c.metric} />
                  </td>
                  <td>{c.rival ? <Interval cell={c.rival} metric={c.metric} name={names[c.rival.variant]} /> : 'no valid runs'}</td>
                  <td>
                    <Compared {...c} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <h3>Overhead without faults</h3>
      <p className="hint">
        Where BLACKBOX costs more than the cheapest rival in the control scenario. These have no interval, so a small difference may be
        noise. Recovery times are not compared here:{' '}
        <a href="#times" onClick={(e) => (e.preventDefault(), document.getElementById('times')?.scrollIntoView())}>
          see every time
        </a>
        .
      </p>
      {higher.length > 0 && (
        <div className="scroll" tabIndex={0} role="group" aria-label="Overhead without faults, table">
          <table>
            <thead>
              <tr>
                <th>Cost</th>
                <th>Provider</th>
                <th className="r">BLACKBOX</th>
                <th className="r">Cheapest rival</th>
                <th>Compared</th>
              </tr>
            </thead>
            <tbody>
              {higher.map(({ mode, label, unit, own, rival }) => (
                <tr key={mode + label}>
                  <td>{label}</td>
                  <td>{mode}</td>
                  <td className="r">{show(own!, unit)}</td>
                  <td className="r">
                    {show(rival!.value, unit)} <span className="faint">{names[rival!.variant]}</span>
                  </td>
                  <td>
                    <Mark tone="bad">
                      {show(own! - rival!.value, unit)} more
                      {rival!.value > 0 && `, ${(own! / rival!.value).toFixed(2)} times as much`}
                    </Mark>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {unknown.length > 0 && (
        <p>Not measured, so not compared: {unknown.map((o) => `${o.label.toLowerCase()} (${o.mode})`).join('; ')}.</p>
      )}
      {higher.length === 0 && unknown.length === 0 && <p>None in these results.</p>}
    </section>
  )
}

const RESULTS = {
  worse: { label: 'Worse', tone: 'bad', icon: 'cross' },
  unclear: { label: 'No clear difference', tone: 'plain', icon: 'similar' },
  tied: { label: 'Tied', tone: 'plain', icon: 'equal' },
  better: { label: 'Better', tone: 'ok', icon: 'check' },
} as const

const Compared = ({ result, gap, own, metric }: Comparison) => {
  if (result === 'none') return <Mark tone="plain">Nothing to compare</Mark>
  const { label, tone, icon } = RESULTS[result]
  const points = `${(Math.abs(gap) * 100).toFixed(1)} points ${gap < 0 ? 'worse' : 'better'}`
  return (
    <Mark tone={tone} icon={icon}>
      {result === 'tied' ? `${label} at ${percent(rate(own, metric))}` : result === 'unclear' ? `${label}: ${points}, intervals overlap` : `${label} by ${points.split(' ', 2).join(' ')}`}
    </Mark>
  )
}

function Balance({ comparisons, coverage: { total, missing } }: { comparisons: Comparison[]; coverage: ReturnType<typeof findCoverage> }) {
  const columns = Object.entries(RESULTS) as [keyof typeof RESULTS, (typeof RESULTS)[keyof typeof RESULTS]][]
  return (
    <section aria-labelledby="balance">
      <h2 id="balance">Summary of the rates</h2>
      <p className="hint">
        BLACKBOX against the best rival in {total - missing.length} of {total} cells, one per scenario and provider. Subcases are not
        counted again. Worse and better only count intervals that do not overlap. A tie is the same rate, and the
        table says which.
      </p>
      {missing.length > 0 && (
        <Notice tone="warn" title={`${plural(missing.length, 'cell')} missing from this summary`}>
          {missing.map((m) => `${words(m.scenario)}, ${m.mode}: ${m.why}`).join('. ')}.
        </Notice>
      )}
      <div className="scroll" tabIndex={0} role="group" aria-label="Summary of the rates, table">
        <table className="balance">
          <thead>
            <tr>
              <th>Rate</th>
              {columns.map(([key, { label }]) => (
                <th key={key} className="r">
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {OPTIONS.map(({ value, label }) => {
              const mine = comparisons.filter((c) => c.metric === value)
              const ties = countTies(mine).map((t) => `${t.count} at ${percent(t.rate)}`)
              return (
                <tr key={value}>
                  <td>{label}</td>
                  {columns.map(([key]) => (
                    <td key={key} className="r">
                      {(key === 'tied' && ties.join(', ')) || mine.filter((c) => c.result === key).length}
                    </td>
                  ))}
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
    </section>
  )
}

const OPTIONS = (Object.keys(METRICS) as Metric[]).map((value) => ({ value, label: METRICS[value].label }))

interface RatesProps {
  cells: Cell[]
  comparisons: Comparison[]
  variants: Summary['variants']
  names: Names
}
function Rates({ cells, comparisons, variants, names }: RatesProps) {
  const [metric, setMetric] = useState<Metric>('completed')
  // Each scenario, then its subcases, in the order of the file.
  const rows = [...new Set(cells.map((c) => c.scenario))].flatMap((scenario) =>
    [...new Set(cells.filter((c) => c.scenario === scenario).map((c) => c.subcase))]
      .sort((a, b) => Number(a !== null) - Number(b !== null))
      .map((subcase) => ({ scenario, subcase })),
  )
  const { hint, better } = METRICS[metric]
  return (
    <section aria-labelledby="rates">
      <h2 id="rates">Every scenario</h2>
      <Choice
        legend="Rate"
        name="metric"
        value={metric}
        options={OPTIONS}
        onChange={setMetric}
        hint={`${hint} ${better === 'high' ? 'Higher' : 'Lower'} is better. The line is the 95% interval, from 0 to 100%.`}
      />
      <div className="scroll" tabIndex={0} role="group" aria-label="Rates by scenario, table">
        <table className="rates">
          <thead>
            <tr>
              <th>Scenario</th>
              {MODES.map((mode) => (
                <th key={mode}>{mode[0].toUpperCase() + mode.slice(1)} provider</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr key={`${row.scenario}/${row.subcase}`} className={row.subcase ? 'sub' : undefined}>
                <th scope="row">{words(row.subcase ?? row.scenario)}</th>
                {MODES.map((mode) => {
                  const key = cellKey({ ...row, mode })
                  const compared = comparisons.find((c) => c.metric === metric && cellKey(c.own) === key)
                  return (
                    <td key={mode}>
                      {variants.map(({ id }) => {
                        const cell = cells.find((c) => c.variant === id && cellKey(c) === key)
                        return cell && <Interval key={id} cell={cell} metric={metric} name={names[id]} />
                      })}
                      {compared && <Compared {...compared} />}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

function Interval({ cell, metric, name }: { cell: Cell; metric: Metric; name?: string }) {
  const { k, low, high } = cell[metric]
  const x = (r: number) => 5 + r * 90
  return (
    <div className={cell.variant === OWN ? 'interval own' : 'interval'} title={`95% interval: ${percent(low)} to ${percent(high)}`}>
      {name && <span className="who">{name}</span>}
      {cell.n > 0 && (
        <svg width="100" height="14" aria-hidden="true">
          <path className="scale" d="M5 7H95M5 4v6M95 4v6" />
          <path className="range" d={`M${x(low)} 7H${Math.max(x(high), x(low) + 2)}`} />
          <circle cx={x(k / cell.n)} cy="7" r="4" />
        </svg>
      )}
      <span>
        {cell.n > 0 ? `${k}/${cell.n}` : k > 0 ? `${k}, no valid runs` : 'no valid runs'}
        {cell.n > 0 && (
          <span className="sr">
            , {percent(rate(cell, metric))}, 95% interval {percent(low)} to {percent(high)}
          </span>
        )}
      </span>
      {cell.harness_errors > 0 && <Mark tone="warn">{plural(cell.harness_errors, 'harness error')}</Mark>}
    </div>
  )
}

function Times({ cells, names }: { cells: Cell[]; names: Names }) {
  const rows = cells.filter((c) => c.subcase === null && (c.scenario === 'control' || c.recovery_ms))
  const ms = (value?: number) => (value === undefined ? '' : duration(value / 1000))
  return (
    <section aria-labelledby="times">
      <h2 id="times">Overhead and recovery time</h2>
      <p className="hint">The control scenario has no faults, so it shows what BLACKBOX costs when nothing goes wrong.</p>
      <div className="scroll" tabIndex={0} role="group" aria-label="Overhead and recovery time, table">
        <table>
          <thead>
            <tr>
              <th>Scenario</th>
              <th>Provider</th>
              <th>Agent</th>
              <th className="r">Whole run, median</th>
              <th className="r">95th percentile</th>
              <th className="r">Recovery, median</th>
              <th className="r">95th percentile</th>
              <th className="r">Recovered runs</th>
              <th className="r">Database writes, median</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={cellKey(c) + c.variant}>
                <td>{words(c.scenario)}</td>
                <td>{c.mode}</td>
                <td>{names[c.variant]}</td>
                <td className="r">{ms(c.duration_ms?.p50)}</td>
                <td className="r">{ms(c.duration_ms?.p95)}</td>
                <td className="r">{ms(c.recovery_ms?.p50)}</td>
                <td className="r">{ms(c.recovery_ms?.p95)}</td>
                <td className="r">{c.recovery_ms?.n ?? ''}</td>
                <td className="r">{c.db_writes_p50 ?? ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
