import type { Variant } from './api'
import { duration, usd } from './format'
import { CHANNELS, type Channel, type Lane } from './lanes'
import { Folds } from './ui'
import { stack, type Timeline } from './waterfall'

const FLAGS = 18
const PROCESS = 22
const ROW = 17
const AXIS = 20

const pen = document.createElement('canvas').getContext('2d')!
/** In whichever weight is wider: in B612 it is not always the bold. */
const measure = (text: string) =>
  Math.max(
    ...['400', '700'].map((weight) => {
      pen.font = `${weight} 11px B612, system-ui, sans-serif`
      return pen.measureText(text).width
    }),
  )

interface Props {
  variant: Variant
  lane?: Lane
  channels: Channel[]
  line: Timeline
  width: number
  label: number
  now: number
  cursor: number | null
  setCursor: (t: number | null) => void
}

/** One recorder strip: the process on top, then a channel per service. The table is its text twin. */
export function Strip({ variant, lane, channels, line, width, label, now, cursor, setCursor }: Props) {
  if (width === 0) return <div className="strip" style={{ height: AXIS + FLAGS + PROCESS + channels.length * ROW }} />
  const plot = width - label
  const calls = lane?.calls ?? []
  const spans = calls.map((c) => ({ start: c.start, end: c.end ?? now }))
  const bars = line.bars(spans)

  const isPaid = (i: number) =>
    calls[i].entry.method === 'POST' && calls[i].channel === 'payments' && !!paidBy(spans[i])
  const paidBy = (s: { start: number; end: number }) => lane?.payments.find((p) => p.at >= s.start && p.at <= s.end + 0.1)

  // More rows for a channel, only if its requests would cover each other.
  const sub: number[] = Array(calls.length).fill(0)
  const tops = {} as Record<Channel, number>
  let y = AXIS + FLAGS + PROCESS
  for (const channel of channels) {
    const mine = calls.flatMap((c, i) => (c.channel === channel ? [i] : []))
    // The amount is written after a payment, so what follows closely goes below it.
    const rows = stack(
      mine.map((i) => ({
        start: spans[i].start,
        end: isPaid(i) ? line.timeAt(line.x(spans[i].end) + 64) : spans[i].end,
      })),
    )
    mine.forEach((i, n) => (sub[i] = rows[n]))
    tops[channel] = y
    y += ROW * Math.max(1, ...rows.map((r) => r + 1))
  }
  const height = y + 4
  const process = AXIS + FLAGS
  const fits = (text: string, room: number) => measure(text) + 14 <= room

  const flags: { x: number; width: number; text: string; tone: string }[] = []
  const flag = (at: number, text: string, tone: string) => {
    const own = line.x(at)
    const last = flags.at(-1)
    const x = Math.max(own, last ? last.x + last.width + 3 : 0)
    const width = measure(text) + 10
    // Pushed far from its line it would point at another moment. The list below has them all.
    if (x - own < 130 && x + width <= plot) flags.push({ x, width, text, tone })
  }
  const marks = [
    ...(lane?.kills ?? []).map((at) => ({ at, text: 'SIGKILL', tone: 'bad' })),
    ...calls.flatMap((c) => {
      const at = c.entry.fault === 'drop_response' ? (paidBy({ start: c.start, end: c.end ?? now })?.at ?? c.end) : null
      return at === null ? [] : [{ at, text: 'ANSWER DROPPED', tone: 'bad' }]
    }),
    ...(lane?.gaps ?? []).filter((g) => g.kind === 'human').map((g) => ({ at: g.start, text: 'STOPS FOR A PERSON', tone: 'warn' })),
  ].sort((a, b) => a.at - b.at)
  for (const m of marks) flag(m.at, m.text, m.tone)

  const move = (clientX: number, target: Element) => {
    const x = clientX - target.getBoundingClientRect().left - label
    setCursor(x >= 0 && x <= plot ? line.timeAt(x) : null)
  }

  return (
    <svg
      className="strip"
      width={width}
      height={height}
      role="img"
      aria-label={
        lane ? `Timeline: ${lane.moments.map((m) => m.text).join('. ') || 'requests in progress'}` : 'Empty timeline'
      }
      onPointerMove={(e) => move(e.clientX, e.currentTarget)}
      onPointerLeave={() => setCursor(null)}
    >
      <defs>
        {(['plain', 'recovery', 'warn'] as const).map((tone) => (
          <pattern key={tone} id={`hatch-${variant}-${tone}`} width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <path d="M0 0v6" className={`hatch ${tone}`} />
          </pattern>
        ))}
      </defs>
      <g className="names">
        <text x={0} y={process + 15}>
          Process
        </text>
        {channels.map((c) => (
          <text key={c} x={0} y={tops[c] + 13}>
            {label < 100 && c === 'fallback' ? 'Fallback' : CHANNELS[c]}
          </text>
        ))}
      </g>
      <g transform={`translate(${label} 0)`}>
        {channels.map((c) => (
          <path key={c} className="rule" d={`M0 ${tops[c] + 0.5}H${plot}`} />
        ))}
        <path className="rule" d={`M0 ${height - 0.5}H${plot}`} />
        {line.ticks.map((t) => {
          const x = Math.round(line.x(t)) + 0.5
          return (
            <g key={t}>
              <path className="grid" d={`M${x} ${AXIS - 4}V${height}`} />
              {line.hasRoom(x) && (
                <text className="tick" x={x + (t ? 0 : -0.5)} y={11} textAnchor={t ? 'middle' : 'start'}>
                  {t < 60 ? `${t} s` : duration(t)}
                </text>
              )}
            </g>
          )
        })}

        {lane?.gaps.map((gap, i) => {
          const x = line.x(gap.start)
          const w = Math.max(2, line.x(gap.end ?? now) - x)
          const tone = gap.kind === 'human' ? 'warn' : gap.kind === 'lease' ? 'recovery' : 'plain'
          const took = duration((gap.end ?? now) - gap.start)
          const name = { human: 'waiting', lease: 'lease wait', restart: 'restart' }[gap.kind]
          const text = [`${name} ${took}`, took].find((t) => fits(t, w))
          return (
            <g key={i} className={`gap ${tone}`}>
              <rect x={x} y={process} width={w} height={height - process - 1} className="wash" />
              <rect x={x} y={process + 3} width={w} height={PROCESS - 6} fill={`url(#hatch-${variant}-${tone})`} />
              {text && (
                <>
                  <rect x={x + 5} y={process + 3} width={measure(text) + 6} height={PROCESS - 6} className="plate" />
                  <text x={x + 8} y={process + 15}>
                    {text}
                  </text>
                </>
              )}
            </g>
          )
        })}

        {lane?.workers.map((w, i) => {
          const x = line.x(w.start)
          const room = line.x(w.end ?? now) - x
          const text = [`process ${w.pid}`, `${w.pid}`].find((t) => fits(t, room))
          return (
            <g key={i} className="worker">
              <rect x={x} y={process + 3} width={Math.max(2, room - 1)} height={PROCESS - 6} />
              {text && (
                <text x={x + 6} y={process + 15}>
                  {text}
                </text>
              )}
            </g>
          )
        })}

        {calls.map((c, i) => {
          const top = tops[c.channel] + sub[i] * ROW
          const { x, width: w } = bars[i]
          const note = c.label && c.end !== null ? (c.label === 'lookup' ? c.answer : c.label) : c.label
          return (
            <g key={i} className={`call ${c.tone}${c.end === null ? ' open' : ''}`}>
              <rect x={x} y={top + 4} width={w} height={ROW - 7} />
              {note && c.channel === 'payments' && !isPaid(i) && (
                <text x={x + w + 6} y={top + 13}>
                  {note}
                </text>
              )}
            </g>
          )
        })}

        {lane?.payments.map((p, i) => {
          const x = line.x(p.at)
          const by = calls.findIndex((_, n) => isPaid(n) && paidBy(spans[n]) === p)
          const y = tops.payments + (by < 0 ? 0 : sub[by] * ROW) + ROW / 2 + 0.5
          return (
            <g key={i} className={`paid${i ? ' bad' : ''}`}>
              <path d={`M${x} ${y - 6}l6 6-6 6-6-6z`} />
              <text x={x + 13} y={y + 4}>
                {[`${usd(p.amount)}${i ? ' again' : ''}`, usd(p.amount)].find((t) => x + 13 + measure(t) <= plot)}
              </text>
            </g>
          )
        })}

        {marks.map((m, i) => (
          <path key={i} className={`cut ${m.tone}`} d={`M${line.x(m.at)} ${AXIS + 2}V${height}`} />
        ))}
        {flags.map((f, i) => (
          <g key={i} className={`flag ${f.tone}`}>
            <rect x={f.x} y={AXIS + 1} width={f.width} height={15} />
            <text x={f.x + 5} y={AXIS + 12}>
              {f.text}
            </text>
          </g>
        ))}
        <Folds line={line} y={AXIS + FLAGS} height={height - AXIS - FLAGS} />
        {cursor !== null && <path className="cursor" d={`M${line.x(cursor)} ${AXIS - 4}V${height}`} />}
      </g>
    </svg>
  )
}
