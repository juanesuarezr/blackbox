import { useEffect, useMemo, useRef, useState } from 'react'
import { ApiError, RECORDED, request, usePoll, useRun, type Agent, type Demo, type Event, type Fault, type Mode, type Variant } from './api'
import { readQuestion } from './answers'
import { Decision } from './Decision'
import { Dependencies } from './Dependencies'
import { clock, duration, offset, plural, usd } from './format'
import { CHANNELS, describeCall, findPending, isAnswered, isNondeterministic, isOpen, judge, nextPoll, readLane, type Channel, type Lane } from './lanes'
import { Strip } from './Strip'
import { Choice, Mark, Notice, useWidth, Waiting } from './ui'
import { findFolds, timeline } from './waterfall'

const MODES = [
  { value: 'idempotent', label: 'Idempotent' },
  { value: 'queryable', label: 'Queryable' },
  { value: 'opaque', label: 'Opaque' },
] as const
const MODE_HINT: Record<Mode, string> = {
  idempotent: 'Two payments with the same key are charged once.',
  queryable: 'It can say whether a payment exists. It does not deduplicate.',
  opaque: 'It neither deduplicates nor answers questions about a payment.',
}
const FAULTS = [
  { value: 'kill', label: 'Kill process' },
  { value: 'drop_response', label: 'Drop response' },
  { value: 'model_down', label: 'Model down' },
  { value: 'none', label: 'None' },
] as const
type FaultName = (typeof FAULTS)[number]['value']
const FAULT_HINT: Record<FaultName, string> = {
  kill: 'SIGKILL once the payment is recorded, before its answer arrives.',
  drop_response: 'The payment is recorded and the connection is cut.',
  model_down: 'The main model answers 503 every time.',
  none: RECORDED ? 'Nothing fails.' : 'Nothing fails, unless you kill the processes by hand.',
}
export const NAMES: Record<Variant, string> = { direct: 'Without BLACKBOX', blackbox: 'With BLACKBOX' }
const VARIANTS = ['direct', 'blackbox'] as const

/** The last demo of this tab, so that a reload or another view does not lose it. */
interface Saved {
  token: string
  mode: Mode
  fault: Fault
  runId: string | null
  kills: Partial<Record<Variant, number[]>>
}
const KEY = 'blackbox-demo'
const NO_KILLS = {}
const restore = (): Saved | null => RECORDED ? null : JSON.parse(sessionStorage.getItem(KEY) ?? 'null')

const nameModel = (model: string) => `${model}, ${model.startsWith('scripted') ? 'a script and not an LLM' : 'a real LLM'}`

export function Live() {
  const [started, setSaved] = useState(restore)
  const [mode, setMode] = useState<Mode>(started?.mode ?? 'queryable')
  const [fault, setFault] = useState<FaultName>(started ? (started.fault ?? 'none') : 'kill')
  const saved: Saved | null = RECORDED ? { token: `${mode}-${fault}`, mode, fault: null, runId: null, kills: NO_KILLS } : started
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<{ title: string; text?: string } | null>(null)
  const { data: demo, error } = usePoll<Demo>(saved && `/api/demo/${saved.token}`, nextPoll)
  // Its worker creates the run, so it does not exist before the first request.
  const { events } = useRun(demo?.agents.blackbox.log.length ? demo!.agents.blackbox.run_id : null)
  const lost = error?.status === 404
  const starting = !!saved && !demo && !error
  const running = !RECORDED && (starting || (!lost && !!demo && VARIANTS.some((v) => demo.agents[v].status === 'running')))

  function save(next: Saved) {
    sessionStorage.setItem(KEY, JSON.stringify(next))
    setSaved(next)
  }

  const recording = useRef<HTMLDivElement>(null)

  async function act(what: string, action: () => Promise<void>) {
    if (busy) return
    setBusy(true)
    setProblem(null)
    try {
      await action()
    } catch (error) {
      if (!(error instanceof ApiError)) throw error
      setProblem(
        error.status === 409
          ? { title: 'A demo is already running', text: 'It may be in another tab. One runs at a time: start again when it ends.' }
          : error.status === 404
            ? { title: 'This server has no live demo', text: 'Start it with: uv run python -m blackbox_demo.controller' }
            : { title: `Could not ${what}`, text: error.status === 503 ? 'The database is unavailable, so nothing was started.' : error.message },
      )
    } finally {
      setBusy(false)
    }
  }
  const start = () =>
    act('start the demo', async () => {
      const demo = await request<Demo>('/api/demo/start', { mode, fault: fault === 'none' ? null : fault })
      save({ token: demo.token, mode, fault: demo.fault, runId: demo.agents.blackbox.run_id, kills: {} })
      recording.current?.focus({ preventScroll: true }) // the button is disabled now, and would lose it
    })
  const kill = () =>
    act('kill the processes', async () => {
      const at = Date.now() / 1000
      const { killed } = await request<{ killed: Variant[] }>('/api/demo/kill', {})
      if (!killed.length) return setProblem({ title: 'No process was alive at that moment', text: 'Between two workers there is nothing to kill.' })
      const kills = { ...saved!.kills }
      for (const variant of killed) kills[variant] = [...(kills[variant] ?? []), at]
      save({ ...saved!, kills })
    })

  return (
    <>
      <h1 className="sr">{RECORDED ? 'Recorded demo' : 'Live demo'}</h1>
      <form className="controls" onSubmit={(e) => (e.preventDefault(), start())}>
        <Choice legend="Payment provider" name="mode" value={mode} options={MODES} onChange={setMode} disabled={running} hint={MODE_HINT[mode]} />
        <Choice legend="Fault" name="fault" value={fault} options={FAULTS} onChange={setFault} disabled={running} hint={FAULT_HINT[fault]} />
        {!RECORDED && (<div className="buttons">
          <button type="submit" className="primary" disabled={running}>
            {running ? 'Running' : demo ? 'Start again' : 'Start'}
          </button>
          <button type="button" className="danger" onClick={kill} disabled={!running}>
            Kill process now
          </button>
        </div>)}
      </form>
      {problem && (
        <Notice tone="bad" title={problem.title}>
          {problem.text}
        </Notice>
      )}
      {lost && (
        <Notice tone="warn" title="This demo is gone">
          The server restarted, and demos live in its memory. {saved?.runId && (
            <>
              The journal is still in the database: <a href={`#/runs/${saved.runId}`}>open the BLACKBOX run</a>.
            </>
          )}
        </Notice>
      )}
      {!lost && saved && !demo && <Waiting what="the demo" error={error} />}
      {!lost && demo && error && (
        <Notice tone="warn" title="Showing the last data received">
          {error.message} Trying again every 2 seconds.
        </Notice>
      )}
      <Recording focus={recording} demo={lost ? undefined : demo} events={lost ? [] : events} kills={saved?.kills ?? NO_KILLS} mode={demo && !lost ? demo.mode : mode} stale={!!error} />
    </>
  )
}

function useNow(ticking: boolean) {
  const [now, setNow] = useState(() => Date.now() / 1000)
  useEffect(() => {
    if (!ticking) return
    const slow = matchMedia('(prefers-reduced-motion: reduce)').matches
    const timer = setInterval(() => setNow(Date.now() / 1000), slow ? 500 : 80)
    return () => clearInterval(timer)
  }, [ticking])
  return now
}

const MIN_SPAN = 12

interface RecordingProps {
  focus: React.RefObject<HTMLDivElement | null>
  demo?: Demo
  events: Event[]
  kills: Saved['kills']
  mode: Mode
  stale: boolean // the server does not answer, so nothing is known to be still going on
}
function Recording({ focus, demo, events, kills, mode, stale }: RecordingProps) {
  const [box, width] = useWidth()
  const [cursor, setCursor] = useState<number | null>(null)
  const states = demo && VARIANTS.map((v) => demo.agents[v].status)
  const live = !!states?.some((s) => s === 'running' || s === 'needs_human') || (!!demo && VARIANTS.some((v) => isOpen(demo.agents[v])))
  const clockNow = useNow(live && !stale)

  const view = useMemo(() => {
    if (!demo) return null
    const starts = VARIANTS.flatMap((v) => demo.agents[v].log.map((e) => e.started_at))
    if (!starts.length) return null
    const t0 = Math.min(...starts)
    const lanes = Object.fromEntries(
      VARIANTS.map((v) => [v, readLane(v, demo.mode, demo.agents[v], v === 'blackbox' ? events : [], kills[v] ?? [], t0)]),
    ) as Record<Variant, Lane>
    return { t0, lanes }
  }, [demo, events, kills])

  const lanes = view && VARIANTS.map((v) => view.lanes[v])
  const moments = lanes?.flatMap((l) => [
    ...l.calls.flatMap((c) => (c.end === null ? [c.start] : [c.start, c.end])),
    ...l.moments.map((m) => m.at),
  ]) ?? [0]
  const now = live && view ? Math.max(clockNow - view.t0, ...moments) : Math.max(...moments)
  const end = Math.max(MIN_SPAN, Math.ceil((now + 0.4) / 2) * 2)
  const label = width < 560 ? 76 : 132
  const line = timeline(Math.max(1, width - label), end, findFolds([...moments, now]))
  const channels = (Object.keys(CHANNELS) as Channel[]).filter(
    (c) => c !== 'fallback' || lanes?.some((l) => l.calls.some((call) => call.channel === c)),
  )
  const answers = events.filter((e) => e.type === 'model_committed')
  const byFallback = answers.filter((e) => e.data.provider === 'fallback')

  const byHand = VARIANTS.filter((v) => kills[v]?.length).map((v) => `${NAMES[v]} (${plural(kills[v]!.length, 'time')})`)
  const labelOf = (options: readonly { value: string; label: string }[], value: string) => options.find((o) => o.value === value)?.label

  return (
    <div ref={focus} className="recording" tabIndex={-1} role="group" aria-label="Recording">
      <div ref={box} className="gauge" />
      <ul className="conditions">
        {demo && (
          <li>
            <strong>Recorded with:</strong> {labelOf(MODES, demo.mode)} provider, fault: {labelOf(FAULTS, demo.fault ?? 'none')}
            {byHand.length > 0 && `. Killed by hand: ${byHand.join(', ')}`}.
          </li>
        )}
        <li>
          <strong>Injected latency:</strong> {demo ? `${demo.injected_latency_ms} ms are added` : 'a fixed delay is added'} before every request, so that
          you can see it.
        </li>
        <li>
          <strong>Model:</strong>{' '}
          {demo ? nameModel(demo.model) : 'named here once a demo starts'}.
          {byFallback.length > 0 &&
            ` The fallback gave ${byFallback.length} of the ${plural(answers.length, 'answer')} to BLACKBOX: ${nameModel(byFallback[0].data.model)}.`}
        </li>
        <li>
          <strong>Same agent:</strong> both lanes run the same code, planned fault and supervisor. Each has its own order number.
        </li>
      </ul>
      <p className="sr" aria-live="polite">
        {states && VARIANTS.map((v, i) => states[i] !== 'running' && `${NAMES[v]}: ${judge(demo!.agents[v], v === 'blackbox' ? events : []).verdict}. `)}
      </p>
      {VARIANTS.map((variant) => (
        <LaneView
          key={variant}
          variant={variant}
          agent={demo?.agents[variant]}
          lane={view?.lanes[variant]}
          {...{ channels, line, width, label, now, cursor, setCursor }}
          events={variant === 'blackbox' ? events : []}
        />
      ))}
      <Dependencies demo={demo} mode={mode} />
    </div>
  )
}

interface LaneProps {
  variant: Variant
  agent?: Agent
  lane?: Lane
  channels: Channel[]
  line: ReturnType<typeof timeline>
  width: number
  label: number
  now: number
  cursor: number | null
  setCursor: (t: number | null) => void
  events: Event[]
}

function LaneView({ variant, agent, lane, events, ...chart }: LaneProps) {
  const { cursor } = chart
  const verdict = agent && lane && judge(agent, events)
  const under = cursor === null ? undefined : lane?.calls.find((c) => c.start <= cursor && (c.end ?? chart.now) >= cursor)
  const pending = findPending(events)
  const { payments = [], erp = [], emails = [] } = agent?.ledger ?? {}
  const total = payments.reduce((sum, p) => sum + p.amount_usd, 0)
  const tone = payments.length > 1 ? 'bad' : 'plain'

  return (
    <section tabIndex={-1} className={`lane ${variant}`} aria-labelledby={`lane-${variant}`}>
      <header>
        <h2 id={`lane-${variant}`}>{NAMES[variant]}</h2>
        <AgentStatus agent={agent} events={events} />
        {pending && <a href={`#decide`} onClick={(e) => (e.preventDefault(), document.getElementById('decide')?.scrollIntoView({ block: 'center' }), document.getElementById('decide')?.focus())}>Answer it</a>}
        <p className="readout" aria-hidden="true">
          {cursor !== null && lane && `${offset(cursor)}  ${under ? describeCall(under) : 'no request'}`}
        </p>
      </header>
      <Strip variant={variant} lane={lane} {...chart} />
      {lane && lane.moments.length > 0 && (
        <ol className="moments">
          {lane.moments.map((m, i) => (
            <li key={i}>
              <span className="at">{offset(Math.max(0, m.at))}</span>
              <Mark tone={m.tone}>{m.text}</Mark>
            </li>
          ))}
        </ol>
      )}
      <div className="ledger">
        <div className={`figures ${tone}`}>
          <h3>Provider's ledger</h3>
          {verdict ? (
            <p>
              <span>
                <b>{payments.length}</b> {payments.length === 1 ? 'payment' : 'payments'}
              </span>
              <span>
                <b>{usd(total)}</b> charged
              </span>
            </p>
          ) : (
            <p className="none">No order yet</p>
          )}
        </div>
        <dl className="claims">
          <div>
            <dt>The agent says</dt>
            <dd>{verdict?.claim ?? 'Nothing yet'}</dd>
          </div>
          <div>
            <dt>The ledger says</dt>
            <dd>{verdict?.ledger ?? 'Nothing yet'}</dd>
          </div>
          {verdict && (
            <div className="verdict">
              <dt className="sr">Compared</dt>
              <dd>
                <Mark tone={verdict.tone}>{verdict.verdict}</Mark>
              </dd>
            </div>
          )}
        </dl>
        <div className="entries">
          {payments.length > 0 && (
            <table>
              <caption className="sr">Payments in the ledger</caption>
              <thead>
                <tr>
                  <th>Recorded</th>
                  <th>Payment</th>
                  <th>Amount</th>
                </tr>
              </thead>
              <tbody>
                {payments.map((p, i) => (
                  <tr key={p.id} className={i ? 'bad' : undefined}>
                    <td>{clock(p.created_at)}</td>
                    <td className="code">{p.id.slice(0, 8)}</td>
                    <td>
                      {usd(p.amount_usd)}
                      {i > 0 && <Mark tone="bad">duplicate</Mark>}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {agent?.run_id && <a href={`#/runs/${encodeURIComponent(agent.run_id)}`}>Open this run in detail</a>}
          {lane && (
            <details>
              <summary>{plural(lane.calls.length, 'request')} as a table</summary>
              <div className="scroll" tabIndex={0} role="group" aria-label={`Requests, ${NAMES[variant]}`}>
                <CallTable lane={lane} />
              </div>
            </details>
          )}
        </div>
      </div>
      {pending && (
        <div id="decide" tabIndex={-1}>
          <Decision
            key={pending.data.approval_id}
            question={readQuestion(pending, events)}
            ledger={({ pay_supplier: payments[0], update_erp: erp[0], send_confirmation: emails[0] } as Record<string, any>)[pending.data.tool] ?? null}
          />
        </div>
      )}
    </section>
  )
}

function AgentStatus({ agent, events }: { agent?: Agent; events: Event[] }) {
  if (!agent) return <Mark tone="plain">Not started</Mark>
  if (isNondeterministic(agent, events)) return <Mark tone="bad" icon="alert">BLACKBOX failed: not deterministic</Mark>
  if (isAnswered(agent, events)) return <Mark tone="warn" icon="running">Answered, waiting to continue</Mark>
  switch (agent.status) {
    case 'running':
      return <Mark tone="plain" icon="running">Running</Mark>
    case 'needs_human':
      return <Mark tone="warn" icon="person">Waiting for a person</Mark>
    case 'completed':
      return <Mark tone="plain" icon="check">Reports success</Mark>
    case 'failed':
      return <Mark tone="bad">Reports failure</Mark>
  }
}

const CallTable = ({ lane }: { lane: Lane }) => (
  <table>
    <thead>
      <tr>
        <th>Start</th>
        <th>Service</th>
        <th>Request</th>
        <th>Took</th>
        <th>Answer</th>
        <th>Injected fault</th>
        <th>Process</th>
      </tr>
    </thead>
    <tbody>
      {lane.calls.map((c, i) => (
        <tr key={i} className={c.tone === 'bad' ? 'bad' : undefined}>
          <td>{offset(c.start)}</td>
          <td>{CHANNELS[c.channel]}</td>
          <td className="code">
            {c.entry.method} {c.entry.path}
          </td>
          <td>{c.end === null ? '' : duration(c.end - c.start)}</td>
          <td>{c.answer}</td>
          <td className="code">{c.entry.fault ?? ''}</td>
          <td>{c.entry.pid}</td>
        </tr>
      ))}
    </tbody>
  </table>
)
