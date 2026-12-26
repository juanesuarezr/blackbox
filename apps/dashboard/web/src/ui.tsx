import { useLayoutEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import type { ApiError } from './api'
import { duration } from './format'
import type { Tone } from './lanes'
import type { Timeline } from './waterfall'

const PATHS = {
  check: 'M2.5 8.5 6 12l7.5-8',
  cross: 'M3.5 3.5l9 9m0-9-9 9',
  alert: 'M8 2 14.5 13.5h-13zM8 6.5v3.2m0 1.6v.7',
  person: 'M8 8a2.8 2.8 0 1 0 0-5.6A2.8 2.8 0 0 0 8 8zm-5.5 6c.4-3 2.6-4.2 5.5-4.2s5.1 1.2 5.5 4.2',
  running: 'M8 2a6 6 0 1 0 6 6M8 4.8V8l2.4 1.6',
  dot: 'M8 5.5a2.5 2.5 0 1 0 0 5 2.5 2.5 0 0 0 0-5z',
  recover: 'M13 8a5 5 0 1 1-1.6-3.7M13 2v3.2H9.8',
  first: 'M4 3v10M12.5 3 6.5 8l6 5z',
  previous: 'M11 3 5 8l6 5z',
  next: 'M5 3l6 5-6 5z',
  last: 'M12 3v10M3.5 3l6 5-6 5z',
  equal: 'M3 6h10M3 10h10',
  similar: 'M2.5 9.5C4.5 5.5 6.5 6 8 8s3.5 2.5 5.5-1.5',
  back: 'M10 3 5 8l5 5',
}
export type IconName = keyof typeof PATHS

export const Icon = ({ name }: { name: IconName }) => (
  <svg className="icon" viewBox="0 0 16 16" aria-hidden="true">
    <path d={PATHS[name]} />
  </svg>
)

const TONE_ICON: Record<Tone, IconName> = {
  plain: 'dot',
  pay: 'dot',
  recovery: 'recover',
  bad: 'cross',
  warn: 'alert',
  ok: 'check',
}

export const Mark = ({ tone, icon, children }: { tone: Tone; icon?: IconName; children: ReactNode }) => (
  <span className={`mark ${tone}`}>
    <Icon name={icon ?? TONE_ICON[tone]} />
    <span>{children}</span>
  </span>
)

const STATUS: Record<string, [Tone, IconName, string]> = {
  PENDING: ['plain', 'dot', 'Pending'],
  RUNNING: ['plain', 'running', 'Running'],
  WAITING_APPROVAL: ['warn', 'person', 'Waiting for approval'],
  WAITING_OPERATION: ['warn', 'running', 'Waiting for another run'],
  NEEDS_HUMAN: ['warn', 'person', 'Needs a person'],
  COMPLETED: ['ok', 'check', 'Completed'],
  FAILED: ['bad', 'cross', 'Failed'],
  NONDETERMINISTIC: ['bad', 'alert', 'Not deterministic'],
  STARTED: ['plain', 'running', 'Started, outcome not recorded'],
  UNKNOWN: ['warn', 'alert', 'Unknown'],
  CLEARED: ['warn', 'dot', 'Cleared by a person'],
  CONFLICT: ['bad', 'alert', 'Conflict'],
  COMMITTED: ['ok', 'check', 'Committed'],
  DENIED: ['bad', 'cross', 'Denied'],
}
export function Status({ value }: { value: string }) {
  const [tone, icon, label] = STATUS[value] ?? ['plain', 'dot', value]
  return (
    <span title={label}>
      <Mark tone={tone} icon={icon}>
        {label}
      </Mark>
    </span>
  )
}

export const Notice = ({ tone, title, children }: { tone: Tone; title: string; children?: ReactNode }) => (
  <div className={`notice ${tone}`} role={tone === 'bad' ? 'alert' : undefined}>
    <Icon name={TONE_ICON[tone]} />
    <div>
      <strong>{title}</strong>
      {children && <p>{children}</p>}
    </div>
  </div>
)

/** While there is nothing to show yet: what is missing, and that it is tried again. */
export function Waiting({ what, error }: { what: string; error?: ApiError }) {
  if (!error) return <p className="loading">Loading {what}</p>
  return (
    <Notice tone="bad" title={error.status === 503 ? 'The database is unavailable' : `Cannot load ${what}`}>
      {error.status !== 503 && `${error.message} `}Trying again every 2 seconds.
    </Notice>
  )
}

/** Where the axis skips a silence: a break across every row, and how much was left out. */
export const Folds = ({ line, y, height, label = 11 }: { line: Timeline; y: number; height: number; label?: number | null }) =>
  line.cuts.map(({ x, seconds }) => (
    <g key={x} className="fold">
      <rect x={x - 3} y={y} width={6} height={height} />
      <path d={`M${x - 3} ${y}v${height}m6 0v${-height}`} />
      {label !== null && (
        <text x={x} y={label} textAnchor="middle">
          {duration(seconds)} cut
        </text>
      )}
    </g>
  ))

export function useWidth() {
  const ref = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)
  useLayoutEffect(() => {
    const observer = new ResizeObserver(([entry]) => setWidth(Math.floor(entry.contentRect.width)))
    observer.observe(ref.current!)
    return () => observer.disconnect()
  }, [])
  return [ref, width] as const
}

export function useMedia(query: string) {
  return useSyncExternalStore(
    (listener) => {
      const media = matchMedia(query)
      media.addEventListener('change', listener)
      return () => media.removeEventListener('change', listener)
    },
    () => matchMedia(query).matches,
  )
}

interface ChoiceProps<T extends string> {
  legend: string
  name: string
  value: T
  options: readonly { value: T; label: string }[]
  onChange: (value: T) => void
  disabled?: boolean
  hint?: string
}
export function Choice<T extends string>({ legend, name, value, options, onChange, disabled, hint }: ChoiceProps<T>) {
  return (
    <fieldset className="choice" disabled={disabled} aria-describedby={hint && `${name}-hint`}>
      <legend>{legend}</legend>
      <div className="segments">
        {options.map((option) => (
          <label key={option.value}>
            <input
              type="radio"
              name={name}
              checked={option.value === value}
              onChange={() => onChange(option.value)}
            />
            <span>{option.label}</span>
          </label>
        ))}
      </div>
      {hint && (
        <p className="hint" id={`${name}-hint`}>
          {hint}
        </p>
      )}
    </fieldset>
  )
}
