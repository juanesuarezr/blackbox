import { useEffect, useRef, useSyncExternalStore } from 'react'
import { RECORDED, useLink, usePoll, type Run } from './api'
import { Benchmark } from './Benchmark'
import { decodeId } from './format'
import { Live } from './Live'
import { RunDetail, RunList } from './Runs'
import { Mark } from './ui'

// Hash routes: the server only knows the files of the build.
const VIEWS = { live: RECORDED ? 'Demo' : 'Live', runs: 'Runs', benchmark: 'Benchmark' }

function useHash() {
  return useSyncExternalStore(
    (listener) => {
      addEventListener('hashchange', listener)
      return () => removeEventListener('hashchange', listener)
    },
    () => location.hash,
  )
}

export function App() {
  const [, view = 'live', id] = useHash().split('/')
  const main = useRef<HTMLElement>(null)
  const page = `${view}/${id ?? ''}`
  const shown = useRef(page)
  useEffect(() => {
    const name = VIEWS[view as keyof typeof VIEWS] ?? 'Live'
    document.title = `${id ? 'Run' : name} · BLACKBOX`
    if (shown.current === page) return
    shown.current = page
    window.scrollTo(0, 0)
    main.current?.focus() // so that a keyboard or a screen reader starts at the new page
  }, [page, view, id])

  return (
    <>
      <a className="skip" href="#main" onClick={(e) => (e.preventDefault(), main.current?.focus())}>
        Skip to content
      </a>
      <header className="top">
        <a className="brand" href="#/live" aria-label="BLACKBOX, live view">
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M0 0h16v16H0z" fill="currentColor" />
            <path d="M3 7h10v2H3z" className="slot" />
          </svg>
          BLACKBOX
        </a>
        <nav aria-label="Views">
          {Object.entries(VIEWS).map(([key, label]) => (
            <a key={key} href={`#/${key}`} aria-current={key === view ? 'page' : undefined}>
              {label}
            </a>
          ))}
        </nav>
        {!RECORDED && <LinkState />}
      </header>
      <main ref={main} id="main" tabIndex={-1}>
        {RECORDED && (
          <p className="recorded">
            <strong>This is a recording.</strong> These runs and their faults really happened. The services and the
            payments were simulated, and where a person had to answer, a script did. Nothing runs here. <a href="https://github.com/juanesuarezr/blackbox">Run it yourself</a>
          </p>
        )}
        {view === 'runs' ? id ? <RunDetail key={id} id={decodeId(id)} /> : <RunList /> : view === 'benchmark' ? <Benchmark /> : <Live />}
      </main>
    </>
  )
}

function LinkState() {
  // One row, only to know whether the server and its database answer.
  usePoll<Run[]>('/api/runs?limit=1', () => 5000)
  const link = useLink()
  return (
    <div className="link" role="status">
      {link === 'connecting' && <Mark tone="plain">Connecting</Mark>}
      {link === 'ok' && <Mark tone="ok">Connected</Mark>}
      {link === 'database' && <Mark tone="bad">Database unavailable, retrying</Mark>}
      {link === 'offline' && <Mark tone="bad">Disconnected, retrying</Mark>}
    </div>
  )
}
