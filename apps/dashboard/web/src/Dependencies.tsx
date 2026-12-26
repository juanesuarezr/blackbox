import type { Demo, Mode } from './api'
import { duration } from './format'
import { CHANNELS, readServices } from './lanes'
import { Mark } from './ui'

const ROW = 30
const HEAD = 30

// Section 7 of the design: what is promised, and on which condition.
const PROMISE: Record<Mode, { title: string; text: string }> = {
  idempotent: {
    title: 'With an idempotent provider',
    text: 'One effect per key, as long as the provider keeps its contract and still remembers the key.',
  },
  queryable: {
    title: 'With a queryable provider',
    text: 'No duplicates, as long as payments settle within the declared time and no frozen worker wakes up late.',
  },
  opaque: {
    title: 'With an opaque provider',
    text: 'BLACKBOX does not send again when in doubt. It stops, and a person decides.',
  },
}

export function Dependencies({ demo, mode }: { demo?: Demo; mode: Mode }) {
  const services = readServices(demo ? [...demo.agents.direct.log, ...demo.agents.blackbox.log] : [])
  const middle = HEAD + (services.length * ROW) / 2
  return (
    <section className="about" aria-labelledby="dependencies">
      <div>
        <h2 id="dependencies">Dependencies</h2>
        <p className="hint">
          Both agents reach every service through the same proxy, which injects the faults and
          {demo ? ` ${demo.injected_latency_ms} ms of` : ''} latency and keeps this log.
        </p>
        <div className="map">
          <svg width="250" height={HEAD + services.length * ROW} aria-hidden="true">
            {[-34, 34].map((dy) => (
              <path key={dy} d={`M96 ${middle + dy}C116 ${middle + dy} 108 ${middle} 128 ${middle}`} />
            ))}
            {services.map((s, i) => {
              const y = HEAD + i * ROW + ROW / 2
              const tone = s.errors + s.lost ? 'bad' : s.calls ? 'used' : ''
              return <path key={s.channel} className={tone} d={`M186 ${middle}C216 ${middle} 214 ${y} 248 ${y}`} />
            })}
            <rect x="0.5" y={middle - 48} width="96" height="28" />
            <text x="48" y={middle - 30}>Without</text>
            <rect x="0.5" y={middle + 20} width="96" height="28" />
            <text x="48" y={middle + 38}>BLACKBOX</text>
            <rect x="128" y={middle - 18} width="58" height="36" className="proxy" />
            <text x="157" y={middle + 4}>Proxy</text>
          </svg>
          <table>
            <caption className="sr">Requests of both agents to each service</caption>
            <thead>
              <tr>
                <th>Service</th>
                <th className="r">Requests</th>
                <th className="r">Median</th>
                <th>Errors</th>
              </tr>
            </thead>
            <tbody>
              {services.map((s) => (
                <tr key={s.channel} className={s.calls ? undefined : 'unused'}>
                  <td>{CHANNELS[s.channel]}</td>
                  <td className="r">{s.calls}</td>
                  <td className="r">{s.median === null ? 'none' : duration(s.median / 1000)}</td>
                  <td>
                    {s.errors + s.lost ? (
                      <Mark tone="bad">
                        {[s.errors && `${s.errors} × HTTP error`, s.lost && `${s.lost} unanswered`].filter(Boolean).join(', ')}
                      </Mark>
                    ) : (
                      <span className="faint">{s.calls ? '0' : ''}</span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
      <div className="promise">
        <h2>What BLACKBOX promises here</h2>
        <h3>{PROMISE[mode].title}</h3>
        <p>{PROMISE[mode].text}</p>
        <h3>With any provider</h3>
        <p>No write is sent before its intention is saved.</p>
        <h3>Not promised</h3>
        <p>
          Without idempotency, the network or the provider can still create a duplicate, and so can a worker frozen just
          before it sends.
        </p>
        <p className="hint">
          The lanes come from the proxy log and the ledger. Lease waits and stops come from the BLACKBOX journal.
        </p>
      </div>
    </section>
  )
}
