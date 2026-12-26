/** JSON whose numbers may not fit in a double, such as 64 bit ids. */

import type { Json } from './api'

const TOKENS = /"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g

/** Digits and exponent, so that 10000.0, 1e4 and 10000 are equal. */
function decimal(text: string): string {
  const [, sign, whole, fraction = '', exponent = '0'] = /^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(text) ?? []
  if (whole === undefined) return text // Infinity
  const digits = (whole + fraction).replace(/^0+/, '')
  const kept = digits.replace(/0+$/, '')
  return kept && `${sign}${kept}e${Number(exponent) - fraction.length + digits.length - kept.length}`
}
const isLossy = (token: string) => token[0] !== '"' && decimal(token) !== decimal(String(Number(token)))

/** The numbers of a valid JSON text that JavaScript would change. */
export const findLossy = (text: string): string[] => (text.match(TOKENS) ?? []).filter(isLossy)

// Not in the types of TypeScript yet, nor in browsers from before 2025.
const { rawJSON } = JSON as unknown as { rawJSON?: (text: string) => Json }

/** JSON.parse, but a number that would be rounded stays exact when it is shown again as JSON. */
export function parseExact(text: string): any {
  if (!findLossy(text).length) return JSON.parse(text)
  const kept: string[] = []
  // Marked by a prefix that no other string of this text has.
  let mark = '#'
  while (text.includes(mark)) mark += '#'
  const quoted = text.replace(TOKENS, (token) => (isLossy(token) ? `"${mark}${kept.push(token) - 1}"` : token))
  return JSON.parse(quoted, (_, value) => {
    if (typeof value !== 'string' || !value.startsWith(mark)) return value
    const token = kept[Number(value.slice(mark.length))]
    return rawJSON ? rawJSON(token) : token
  })
}
