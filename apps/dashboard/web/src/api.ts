/** The API of docs/api.md, and hooks that keep its answers fresh and recover by themselves. */

import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { parseExact } from './exact'

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json }
export type Fields = { [key: string]: Json }

export interface Run {
  run_id: string
  agent: string
  input: Json
  status: string
  result: Json
  error: string | null
  lease_epoch: number
  created_at: string
  updated_at: string
}

export interface Event {
  seq: number
  type: string
  position: number | null
  data: Record<string, any> // its fields depend on the type
  at: string
}

export interface Call {
  position: number
  tool: string
  effect: 'read' | 'write' | null
  key: string | null
  args: Json
  status: string
  started_at: string
  ended_at: string | null
  attempts: number | null
  error: string | null
  result: Json
  source: 'call' | 'lookup' | 'operation' | 'human' | null
  policy: { decision: string; rule: string | null; reason: string; policy_hash: string } | null
  provider: string | null
  model: string | null
  input_tokens: number | null
  output_tokens: number | null
  cost_usd: string
}

export interface RunState {
  seq: number
  status: string
  epoch: number
  model_cost_usd: string
  spend_usd: string
  result: Json
  error: string | null
  waiting_for: {
    kind: 'policy' | 'unknown' | 'operation'
    tool: string | null
    position: number | null
    approval_id: string | null
  } | null
  calls: Call[]
}

export interface Approval {
  id: string
  run_id: string
  kind: 'policy' | 'unknown'
  tool: string
  business_key: string | null
  args: Json
  reason: string
  created_at: string
  approved: boolean | null
  decided_by: string | null
}

export type Mode = 'idempotent' | 'queryable' | 'opaque'
export type Fault = 'kill' | 'drop_response' | 'model_down' | null
export type Variant = 'direct' | 'blackbox'

export interface LogEntry {
  method: string
  path: string
  started_at: number
  duration_ms: number | null
  status: number | null
  fault: string | null
  pid: number | null
  signalled: boolean
}

export interface Payment {
  id: string
  amount_usd: number
  reference: string | null
  created_at: string
  [key: string]: Json
}

export interface Agent {
  order: { po_id: string; sku: string }
  run_id: string | null
  status: 'running' | 'needs_human' | 'completed' | 'failed'
  outcome: { claimed_success: boolean; needs_human: boolean; restarts: number; ended_at: number; nondeterministic?: boolean; exit_codes?: number[] } | null
  log: LogEntry[]
  ledger: { payments: Payment[]; erp: Json[]; emails: Json[] }
}

export interface Demo {
  token: string
  mode: Mode
  fault: Fault
  model: string
  injected_latency_ms: number
  agents: Record<Variant, Agent>
}

/** The static site: real runs saved by record.mjs, and no server behind it. */
export const RECORDED = import.meta.env.MODE === 'recorded'

export const recordedPath = (path: string) => `${path.replace('/state?seq=', '/state-').replace(/\?.*/, '')}.json`

export const FINAL = ['COMPLETED', 'FAILED', 'NONDETERMINISTIC']
const RETRY_MS = 2000

/** `status` is 0 if the server could not be reached. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message)
  }
}

export type Link = 'connecting' | 'ok' | 'database' | 'offline'
let link: Link = 'connecting'
const listeners = new Set<() => void>()

function setLink(next: Link) {
  if (next === link) return
  link = next
  listeners.forEach((listener) => listener())
}

export const useLink = () =>
  useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => link,
  )

export async function request<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  let response: Response
  let text: string
  try {
    response = await fetch(RECORDED ? recordedPath(path) : path, {
      signal,
      ...(body === undefined
        ? {}
        : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }),
    })
    text = await response.text()
  } catch (error) {
    if (!signal?.aborted) setLink('offline')
    throw signal?.aborted ? error : new ApiError(0, 'The server cannot be reached.')
  }
  let answer: any
  try {
    answer = text ? parseExact(text) : null
  } catch {
    answer = null
  }
  if (response.ok) {
    setLink('ok')
    return answer
  }
  if (response.status >= 500 && !answer?.detail) {
    // The development proxy answers this when nothing listens behind it.
    setLink('offline')
    throw new ApiError(0, 'The server cannot be reached.')
  }
  setLink(response.status === 503 ? 'database' : 'ok')
  const detail = answer?.detail
  throw new ApiError(
    response.status,
    Array.isArray(detail) ? detail.map((d) => d.msg).join('. ') : (detail ?? `HTTP ${response.status}`),
  )
}

/** GET `path`, again after `every(data)` ms, and after any error but a 404. The last data stays. */
export function usePoll<T>(path: string | null, every: (data: T) => number | null) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: ApiError }>({ path })
  const interval = useRef(every)
  interval.current = every
  useEffect(() => {
    if (path === null) return
    const abort = new AbortController()
    let timer: number | undefined
    const load = async () => {
      let next: number | null
      try {
        const data = await request<T>(path, undefined, abort.signal)
        setState({ path, data })
        next = interval.current(data)
      } catch (error) {
        if (!(error instanceof ApiError)) return // aborted
        setState((old) => ({ path, data: old.path === path ? old.data : undefined, error }))
        next = error.status === 404 ? null : RETRY_MS
      }
      if (next !== null && !RECORDED && !abort.signal.aborted) timer = window.setTimeout(load, next)
    }
    load()
    return () => {
      abort.abort()
      clearTimeout(timer)
    }
  }, [path])
  return state.path === path ? state : { path }
}

/** A run and its events, followed until it ends. */
export function useRun(id: string | null) {
  const [state, setState] = useState<{ id: string | null; run?: Run; events: Event[]; error?: ApiError }>({
    id,
    events: [],
  })
  useEffect(() => {
    if (id === null) return
    const abort = new AbortController()
    const path = `/api/runs/${encodeURIComponent(id)}`
    let source: EventSource | undefined
    let timer: number | undefined

    const load = async () => {
      try {
        const { events, ...run } = await request<Run & { events: Event[] }>(path, undefined, abort.signal)
        setState({ id, run, events })
        if (!FINAL.includes(run.status)) follow(events.at(-1)?.seq ?? 0)
      } catch (error) {
        if (!(error instanceof ApiError)) return
        setState((old) => (old.id === id ? { ...old, error } : { id, events: [], error }))
        if (error.status !== 404) timer = window.setTimeout(load, RETRY_MS)
      }
    }
    const follow = (after: number) => {
      const stream = (source = new EventSource(`${path}/stream?after=${after}`))
      stream.onmessage = ({ data }) => {
        const event: Event = parseExact(data)
        setState((old) =>
          event.seq > (old.events.at(-1)?.seq ?? 0) ? { ...old, events: [...old.events, event] } : old,
        )
      }
      stream.addEventListener('end', () => stream.close())
      stream.onerror = () => {
        // The browser retries a cut connection itself, but gives up after an HTTP error.
        if (stream.readyState === EventSource.CLOSED) timer = window.setTimeout(load, RETRY_MS)
      }
    }
    load()
    return () => {
      abort.abort()
      source?.close()
      clearTimeout(timer)
    }
  }, [id])
  return state.id === id ? state : { id, events: [] as Event[] }
}
