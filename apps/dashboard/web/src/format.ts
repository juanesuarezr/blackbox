import type { Json } from './api'

const USD = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', minimumFractionDigits: 0, maximumFractionDigits: 12 })
/** A string is formatted without going through a double, so it is never rounded. */
export const usd = (value: number | string) => USD.format(value as number)

export const seconds = (iso: string) => Date.parse(iso) / 1000

export function duration(s: number): string {
  if (s > 0 && s < 0.001) return '<1 ms'
  if (s < 1) return `${Math.round(s * 1000)} ms`
  if (s < 60) return `${s.toFixed(1)} s`
  const whole = Math.round(s)
  if (whole < 3600) return `${Math.floor(whole / 60)} m ${whole % 60} s`
  return `${Math.floor(whole / 3600)} h ${Math.floor((whole % 3600) / 60)} m`
}

export const offset = (s: number) => (s < 60 ? `${s.toFixed(2)} s` : duration(s))

export const clock = (iso: string) => new Date(iso).toLocaleTimeString('en-GB')

export const dateTime = (iso: string) =>
  new Date(iso).toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' })

export const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`

/** An id from the address bar, which anybody can edit. */
export function decodeId(text: string): string {
  try {
    return decodeURIComponent(text)
  } catch {
    return text
  }
}

export const pretty = (value: Json | undefined) => JSON.stringify(value, null, 2)
