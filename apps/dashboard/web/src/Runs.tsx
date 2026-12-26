import { useEffect, useRef, useState } from 'react'
import { ApiError, FINAL, request, usePoll, useRun, type Approval, type Call, type Event, type Json, type Run, type RunState } from './api'
import { ASKS, isConflict, readQuestion } from './answers'
import { Decision } from './Decision'
import { clock, dateTime, duration, offset, plural, pretty, seconds, usd } from './format'
import { pieces, readUsage, sayCost, sayEvent, sayTokens } from './journal'
import { Folds, Icon, Mark, Notice, Status, useMedia, useWidth, Waiting, type IconName } from './ui'
import { findFolds, timeline, type Timeline } from './waterfall'

const LIMIT = 100

const nameOf = (input: Json) =>
  input && typeof input === 'object' && !Array.isArray(input) && typeof input.po_id === 'string'
    ? input.po_id
    : (JSON.stringify(input) ?? '')

export function RunList() {
  const { data: runs, error } = usePoll<Run[]>(`/api/runs?limit=${LIMIT}`, () => 2000)
  const { data: approvals } = usePoll<Approval[]>('/api/approvals', () => 2000)
  const pending = approvals?.filter((a) => a.approved === null) ?? []
  return (
    <>
      <div className="title">
        <h1>Runs</h1>
        {runs && <p className="hint">{runs.length < LIMIT ? plural(runs.length, 'run') : `The newest ${LIMIT}`}, newest first</p>}
      </div>
      {error && runs && (
        <Notice tone="warn" title="Showing the last data received">
          {error.message} Trying again every 2 seconds.
        </Notice>
      )}
      {pending.length > 0 && (
        <section className="pending" aria-labelledby="pending">
          <h2 id="pending">
            <Mark tone="warn" icon="person">
              {pending.length === 100 ? '100 or more decisions' : plural(pending.length, 'decision')} waiting for a person
            </Mark>
          </h2>
          <ul>
            {pending.slice(0, 5).map((a) => (
              <li key={a.id}>
                <a href={`#/runs/${encodeURIComponent(a.run_id)}`} className="code">
                  {a.tool} {a.business_key}
                </a>
                <span>{ASKS[isConflict(a) ? 'conflict' : a.kind]}</span>
                <span className="faint">since {dateTime(a.created_at)}</span>
              </li>
            ))}
            {pending.length > 5 && <li className="faint">and {pending.length - 5} more, marked in the list</li>}
          </ul>
        </section>
      )}
      {!runs ? (
        <Waiting what="the runs" error={error} />
      ) : runs.length === 0 ? (
        <div className="empty">
          <h2>No runs yet</h2>
          <p>
            Every run of an agent that uses BLACKBOX appears here. <a href="#/live">Start the live demo</a> to record one.
          </p>
        </div>
      ) : (
        <table className="runs">
          <thead>
            <tr>
              <th>Status</th>
              <th>Input</th>
              <th className="wide">Agent</th>
              <th className="wide">Run</th>
              <th className="medium">Started</th>
              <th className="r medium">Took</th>
              <th className="r medium" title="How many workers have taken the run">Workers</th>
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => (
              <tr key={run.run_id}>
                <td>
                  <Status value={run.status} />
                </td>
                <td>
                  <a href={`#/runs/${encodeURIComponent(run.run_id)}`} className="code">
                    {nameOf(run.input)}
                  </a>
                  {run.error && <div className="hint clip">{run.error}</div>}
                </td>
                <td className="wide">{run.agent}</td>
                <td className="wide code faint">{run.run_id.slice(0, 12)}</td>
                <td className="medium">{dateTime(run.created_at)}</td>
                <td className="medium r">
                  {FINAL.includes(run.status) ? duration(seconds(run.updated_at) - seconds(run.created_at)) : <span className="faint">open</span>}
                </td>
                <td className="medium r">{run.lease_epoch}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  )
}

// The state after an event never changes, so each one is asked once.
// shortcut: never emptied, a few KB per event looked at; bound it if tabs stay open for days.
const states = new Map<string, Promise<RunState>>()

function useStateAt(id: string, seq: number | undefined) {
  const [state, setState] = useState<RunState>()
  const [error, setError] = useState<ApiError>()
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    if (seq === undefined) return
    const key = `${id}/${seq}`
    let current = true
    let timer: number | undefined
    const asked = states.get(key) ?? request<RunState>(`/api/runs/${encodeURIComponent(id)}/state?seq=${seq}`)
    states.set(key, asked)
    asked.then(
      (answer) => current && (setState(answer), setError(undefined)),
      (problem) => {
        states.delete(key)
        if (!current) return
        setError(problem)
        timer = window.setTimeout(() => setAttempt((n) => n + 1), 2000)
      },
    )
    return () => {
      current = false
      clearTimeout(timer)
    }
  }, [id, seq, attempt])
  return { state, error }
}

export function RunDetail({ id }: { id: string }) {
  const { run, events, error } = useRun(id)
  const [index, setIndex] = useState<number | null>(null) // events applied; null follows the present
  const [chosen, setChosen] = useState<number | null>()
  const wide = useMedia('(min-width: 1180px)')
  const lastSeq = events.at(-1)?.seq
  const past = index !== null
  const seq = past ? (index === 0 ? 0 : events[index - 1].seq) : lastSeq
  const { state: latest, error: latestError } = useStateAt(id, lastSeq)
  const { state: shown, error: shownError } = useStateAt(id, seq)

  const open = !!latest && !FINAL.includes(latest.status)
  const [clockNow, setClockNow] = useState(() => Date.now() / 1000)
  useEffect(() => {
    if (!open) return
    const timer = setInterval(() => setClockNow(Date.now() / 1000), 500)
    return () => clearInterval(timer)
  }, [open])

  if (error?.status === 404) {
    return (
      <div className="empty">
        <h1>No such run</h1>
        <p>
          This database has no run <span className="code">{id}</span>. <a href="#/runs">See all runs</a>.
        </p>
      </div>
    )
  }
  if (!run || !shown || !latest) return <Waiting what="the run" error={error ?? latestError ?? shownError} />

  const t0 = seconds(events[0].at)
  const visible = events.slice(0, index ?? events.length)
  const lastAt = seconds(events.at(-1)!.at)
  const now = open ? Math.max(clockNow, lastAt) : lastAt
  const moment = past ? (index === 0 ? t0 : seconds(events[index - 1].at)) : now
  const firstWrite = latest.calls.find((c) => c.effect === 'write')?.position
  const selected = chosen === undefined && wide ? (latest.waiting_for?.position ?? firstWrite ?? null) : (chosen ?? null)
  const call = shown.calls.find((c) => c.position === selected)
  const go = (next: number) => setIndex(next >= events.length ? null : Math.max(0, next))
  const waiting = shown.waiting_for
  const asked = waiting?.approval_id && events.find((e) => e.type === 'approval_requested' && e.data.approval_id === waiting.approval_id)
  const decided = visible.findLast((e) => e.type === 'approval_decided')
  const usage = readUsage(visible)

  return (
    <div className={past ? 'detail past' : 'detail'} tabIndex={-1}>
      <div className="title">
        <a href="#/runs" className="up">
          <Icon name="back" /> Runs
        </a>
        <h1 className="code">{nameOf(run.input)}</h1>
        <p className="hint code">{run.run_id}</p>
      </div>
      <TimeTravel events={events} index={index} go={go} t0={t0} />
      {(error || latestError || shownError) && (
        <Notice tone="warn" title="Showing the last data received">
          {(shownError ?? latestError ?? error)!.message} Trying again every 2 seconds.
        </Notice>
      )}
      <dl className="facts" aria-busy={shown.seq !== seq}>
        <Fact name={past ? 'Status then' : 'Status'}>
          <Status value={shown.status} />
        </Fact>
        <Fact name="Agent">{run.agent}</Fact>
        <Fact name="Started">{dateTime(run.created_at)}</Fact>
        <Fact name={past ? 'Elapsed then' : 'Elapsed'}>{duration(moment - t0)}</Fact>
        <Fact name="Workers so far">{shown.epoch}</Fact>
        <Fact name="Spend">{usd(shown.spend_usd)}</Fact>
        <Fact name="Model cost">{sayCost(shown.model_cost_usd, usage)}</Fact>
        <Fact name="Tokens">{sayTokens(usage)}</Fact>
        {decided && <Fact name="Last human decision">{sayEvent(decided).text}</Fact>}
      </dl>
      {shown.error && <Notice tone="bad" title={shown.error} />}
      {waiting?.kind === 'operation' && (
        <Notice tone="warn" title={`Paused: another run holds the key of this ${waiting.tool ?? 'call'}`}>
          That run may be working, stopped or waiting for a person. When a worker takes this run again, it reuses the result if there is
          one. If that call failed, was cleared by a person, or its run ended without knowing, this run resolves it. Otherwise it goes on
          waiting.
        </Notice>
      )}
      {asked && past && (
        <Notice tone="warn" title="At this moment the run was waiting for a person">
          This is the past, so it cannot be answered here.
        </Notice>
      )}
      {asked && !past && (
        <Decision
          key={asked.data.approval_id}
          question={readQuestion(asked, events)}
        />
      )}
      <div className={call || wide ? 'split' : ''}>
        <div>
          <Waterfall
            {...{ latest, shown, visible, events, t0, now, moment, past, selected }}
            select={(position) => setChosen(position)}
          />
          <History events={events} index={index} t0={t0} go={go} select={setChosen} />
        </div>
        {(call || wide) && (
          <CallPanel key={selected} call={call} events={visible} t0={t0} overlay={!wide} past={past} close={() => setChosen(null)} selected={selected} />
        )}
      </div>
    </div>
  )
}

const Fact = ({ name, children }: { name: string; children: React.ReactNode }) => (
  <div>
    <dt>{name}</dt>
    <dd>{children}</dd>
  </div>
)

function TimeTravel({ events, index, go, t0 }: { events: Event[]; index: number | null; go: (i: number) => void; t0: number }) {
  const total = events.length
  const value = index ?? total
  const event = value ? events[value - 1] : undefined
  const past = index !== null
  const what = event ? event.type : 'before the first event'
  const step = (name: IconName, label: string, to: number, off: boolean) => (
    <button type="button" className="icon-button" aria-label={label} title={label} disabled={off} onClick={() => go(to)}>
      <Icon name={name} />
    </button>
  )
  return (
    <section className="travel" aria-label="Time travel">
      <div className="where">
        {past ? (
          <p>
            <strong>Viewing the past.</strong> Read-only: looking repeats nothing and changes nothing.
          </p>
        ) : (
          <p>
            <strong>Now.</strong> Move the slider to see the run after each event. Arrow keys go one by one.
          </p>
        )}
        <p>
          event {value} of {total}, {what}
          {event && `, +${offset(seconds(event.at) - t0)}`}
        </p>
      </div>
      <div className="slider">
        {step('first', 'Before the first event', 0, value === 0)}
        {step('previous', 'Previous event', value - 1, value === 0)}
        <div>
          <svg className="stops" viewBox={`0 0 ${total} 1`} preserveAspectRatio="none" aria-hidden="true">
            {events.map((e, i) => {
              const { tone } = sayEvent(e)
              return <path key={e.seq} className={`${tone}${i < value ? '' : ' future'}`} d={`M${i + 1} 0V1`} />
            })}
          </svg>
          <input
            type="range"
            min={0}
            max={total}
            value={value}
            onChange={(e) => go(e.target.valueAsNumber)}
            aria-label="Event"
            aria-valuetext={`Event ${value} of ${total}, ${what}`}
          />
        </div>
        {step('next', 'Next event', value + 1, value === total)}
        <button type="button" className="now" disabled={!past} onClick={() => go(total)}>
          Return to now
        </button>
      </div>
    </section>
  )
}

const SOURCE = { call: 'its own call', lookup: 'provider lookup', operation: 'saved for its key', human: 'a person' }
const ROW = 26

interface WaterfallProps {
  latest: RunState
  shown: RunState
  visible: Event[]
  events: Event[]
  t0: number
  now: number
  moment: number
  past: boolean
  selected: number | null
  select: (position: number) => void
}

function Waterfall({ latest, shown, visible, events, t0, now, moment, past, selected, select }: WaterfallProps) {
  const [box, width] = useWidth()
  const moments = [
    ...events.map((e) => seconds(e.at) - t0),
    ...latest.calls.flatMap((c) => [seconds(c.started_at) - t0, seconds(c.ended_at ?? c.started_at) - t0]),
    now - t0,
  ]
  const line = timeline(Math.max(1, width), Math.max(0.001, now - t0), findFolds(moments))
  const takeovers = visible.filter((e) => e.type === 'run_claimed' && e.data.epoch > 1).map((e) => line.x(seconds(e.at) - t0))
  const playhead = past ? line.x(moment - t0) : null
  return (
    <section aria-labelledby="waterfall">
      <h2 id="waterfall">Calls</h2>
      <table className="waterfall">
        <thead>
          <tr>
            <th className="tool">Call</th>
            <th className="state">Status</th>
            <th className="took r wide">Took</th>
            <th className="axis">
              <div ref={box}>
                <span className="sr">Timeline</span>
                <Axis line={line} width={width} takeovers={takeovers} playhead={playhead} />
              </div>
            </th>
          </tr>
        </thead>
        <tbody>
          {latest.calls.map(({ position, tool }) => {
            const call = shown.calls.find((c) => c.position === position)
            const local = tool === 'context_lost'
            return (
              <tr
                key={position}
                className={[call ? '' : 'later', local ? 'local' : '', position === selected ? 'selected' : ''].join(' ')}
                onClick={() => call && select(position)}
              >
                <td>
                  <button type="button" disabled={!call} aria-pressed={position === selected}>
                    <span className="faint">{position}</span> {tool}
                  </button>
                </td>
                <td>
                  {call ? <Status value={call.status} /> : <span className="faint">Not yet</span>}
                </td>
                <td className="r wide">{call?.ended_at && duration(seconds(call.ended_at) - seconds(call.started_at))}</td>
                <td className="bar">
                  {width > 0 && (
                    <svg width={width} height={ROW} aria-hidden="true">
                      {line.ticks.map((t) => (
                        <path key={t} className="grid" d={`M${Math.round(line.x(t)) + 0.5} 0V${ROW}`} />
                      ))}
                      {takeovers.map((x) => (
                        <path key={x} className="takeover" d={`M${x} 0V${ROW}`} />
                      ))}
                      {call && <CallBar call={call} events={visible} line={line} t0={t0} now={moment} />}
                      <Folds line={line} y={0} height={ROW} label={null} />
                      {playhead !== null && <path className="playhead" d={`M${playhead} 0V${ROW}`} />}
                    </svg>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      <ul className="key">
        <li><i className="plain" /> read, model or local step</li>
        <li><i className="pay" /> write, from its intention to its result</li>
        <li><i className="warn" /> outcome unknown, or waiting for a person</li>
        <li><i className="line" /> a new worker took over</li>
      </ul>
    </section>
  )
}

function CallBar({ call, events, line, t0, now }: { call: Call; events: Event[]; line: Timeline; t0: number; now: number }) {
  const parts = pieces(call, events)
  const bars = line.bars(parts.map((p) => ({ start: p.start - t0, end: (p.end ?? now) - t0 })))
  const tone = (status: string) =>
    ['UNKNOWN', 'NEEDS_HUMAN', 'WAITING_APPROVAL', 'CLEARED'].includes(status)
      ? 'warn'
      : ['FAILED', 'DENIED', 'CONFLICT'].includes(call.status)
        ? 'bad'
        : call.effect === 'write'
          ? 'pay'
          : 'plain'
  return parts.map((p, i) => (
    <rect
      key={i}
      className={`${tone(p.status)}${p.end === null ? ' open' : ''}`}
      x={bars[i].x}
      y={8}
      width={Math.max(2, bars[i].width - (i < parts.length - 1 ? 1 : 0))}
      height={ROW - 16}
    />
  ))
}

function Axis({ line, width, takeovers, playhead }: { line: Timeline; width: number; takeovers: number[]; playhead: number | null }) {
  if (!width) return null
  return (
    <svg width={width} height={ROW} aria-hidden="true">
      {line.ticks.map((t) => {
        const x = Math.round(line.x(t)) + 0.5
        return (
          <g key={t}>
            <path className="grid" d={`M${x} ${ROW - 6}V${ROW}`} />
            {line.hasRoom(x) && (
              <text className="tick" x={t ? x : 0} y={14} textAnchor={t ? 'middle' : 'start'}>
                {t < 60 ? `${t} s` : duration(t)}
              </text>
            )}
          </g>
        )
      })}
      {takeovers.map((x) => (
        <path key={x} className="takeover" d={`M${x} ${ROW - 8}V${ROW}`} />
      ))}
      <Folds line={line} y={ROW - 6} height={6} label={14} />
      {playhead !== null && <path className="playhead head" d={`M${playhead - 5} ${ROW - 9}h10l-5 9z`} />}
    </svg>
  )
}

interface HistoryProps {
  events: Event[]
  index: number | null
  t0: number
  go: (i: number) => void
  select: (position: number) => void
}
function History({ events, index, t0, go, select }: HistoryProps) {
  const current = index ?? events.length
  return (
    <section aria-labelledby="history">
      <h2 id="history">Event history</h2>
      <p className="hint">Select an event to see the run as it was right after it.</p>
      <ol className="history">
        {events.map((e, i) => {
          const { text, tone } = sayEvent(e)
          return (
            <li key={e.seq} className={i < current ? undefined : 'later'}>
              <button
                type="button"
                aria-current={i === current - 1 ? 'step' : undefined}
                onClick={() => {
                  go(i + 1)
                  if (e.position !== null && matchMedia('(min-width: 1180px)').matches) select(e.position)
                }}
              >
                <span className="seq">{e.seq}</span>
                <span className="at">+{offset(seconds(e.at) - t0)}</span>
                <span className="code type">{e.type}</span>
                <span className="what">
                  {e.data.tool && <span className="code">{e.data.tool} </span>}
                  <Mark tone={tone}>{text}</Mark>
                </span>
              </button>
            </li>
          )
        })}
      </ol>
    </section>
  )
}

interface PanelProps {
  call?: Call
  events: Event[]
  t0: number
  overlay: boolean
  past: boolean
  selected: number | null
  close: () => void
}
function CallPanel({ call, events, t0, overlay, past, selected, close }: PanelProps) {
  const panel = useRef<HTMLElement>(null)
  useEffect(() => {
    if (!overlay) return
    const before = document.activeElement as HTMLElement | null
    panel.current?.focus()
    return () => before?.focus()
  }, [overlay])
  if (!call) {
    return (
      <aside className="panel" aria-label="Selected call">
        <p className="hint">
          {selected === null ? 'Select a call to see its arguments, result and policy decision.' : 'This call had not started at this moment.'}
        </p>
      </aside>
    )
  }
  const mine = events.filter((e) => e.position === call.position)
  const usage = readUsage(mine)
  const decided = mine.filter((e) => e.type === 'approval_decided')
  const row = (name: string, value: React.ReactNode) =>
    value !== null && value !== undefined && (
      <div>
        <dt>{name}</dt>
        <dd>{value}</dd>
      </div>
    )
  return (
    <aside
      ref={panel}
      className={overlay ? 'panel overlay' : 'panel'}
      aria-label={`Call ${call.position}, ${call.tool}`}
      tabIndex={-1}
      onKeyDown={(e) => e.key === 'Escape' && close()}
    >
      <header>
        <h2 className="code">{call.tool}</h2>
        <button type="button" className="icon-button" aria-label="Close" onClick={close}>
          <Icon name="cross" />
        </button>
      </header>
      {past && <p className="hint">As it was at the moment shown.</p>}
      <dl>
        {row('Status', <Status value={call.status} />)}
        {row('Effect', call.effect === 'write' ? 'Writes outside' : call.effect === 'read' ? 'Only reads' : null)}
        {row('Result from', call.source && SOURCE[call.source])}
        {row('Key', call.key && <span className="code">{call.key}</span>)}
        {row('Attempts', call.attempts === null ? null : call.attempts)}
        {row('Started', <span>{clock(call.started_at)}, +{offset(seconds(call.started_at) - t0)}</span>)}
        {row('Took', call.ended_at && <span>{duration(seconds(call.ended_at) - seconds(call.started_at))}</span>)}
        {row(call.status === 'COMMITTED' ? 'Last error, recovered' : 'Error', call.error)}
      </dl>
      {call.model && (
        <>
          <h3>Model</h3>
          <dl>
            {row('Provider', call.provider)}
            {row('Model', <span className="code">{call.model}</span>)}
            {row('Tokens', <span>{usage.unreported || call.input_tokens === null ? sayTokens(usage) : `${call.input_tokens} in, ${call.output_tokens} out`}</span>)}
            {row('Cost', <span>{sayCost(call.cost_usd, usage)}</span>)}
          </dl>
        </>
      )}
      {call.policy && (
        <>
          <h3>Policy decision</h3>
          <dl>
            {row('Decision', call.policy.decision.replace('_', ' '))}
            {row('Rule', call.policy.rule ?? 'none')}
            {row('Reason', call.policy.reason)}
            {row('Rules hash', <span className="code" title={call.policy.policy_hash}>{call.policy.policy_hash.slice(0, 12)}</span>)}
          </dl>
        </>
      )}
      {decided.map((e) => (
        <div key={e.seq}>
          <h3>Human decision</h3>
          <dl>
            {row('Answer', sayEvent({ ...e, data: { ...e.data, note: '' } }).text)}
            {row('Name', `${e.data.by} (as typed, not verified)`)}
            {row('Note', e.data.note || null)}
          </dl>
        </div>
      ))}
      <Code title="Arguments" value={call.args} />
      {call.ended_at && <Code title="Result" value={call.result} />}
      <h3>Events of this call</h3>
      <ol className="mine">
        {mine.map((e) => (
          <li key={e.seq}>
            <span className="at">+{offset(seconds(e.at) - t0)}</span> <Mark tone={sayEvent(e).tone}>{sayEvent(e).text}</Mark>
          </li>
        ))}
      </ol>
    </aside>
  )
}

const Code = ({ title, value }: { title: string; value: Json }) => (
  <>
    <h3>{title}</h3>
    <pre tabIndex={0} role="group" aria-label={title}>{pretty(value)}</pre>
  </>
)
