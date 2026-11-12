import type { Visit } from './api'

export const UTM_FIELDS = ['source', 'medium', 'campaign', 'content', 'term'] as const
export type UtmField = (typeof UTM_FIELDS)[number]
export const UTM_MAX = 100

export function activeTimeText(seconds: number): string {
  const total = Math.max(0, Math.round(seconds))
  const hours = Math.floor(total / 3600)
  const minutes = Math.floor((total % 3600) / 60)
  const rest = total % 60
  const parts: string[] = []
  if (hours) parts.push(`${hours} h`)
  if (minutes) parts.push(`${minutes} min`)
  if (rest || parts.length === 0) parts.push(`${rest} s`)
  return parts.join(' ')
}

export function visitLabel(utm: Visit['utm']): string {
  return utm.content || utm.campaign || utm.source || utm.medium || utm.term || '–'
}

export function scrollText(visit: Pick<Visit, 'scroll_max_pct' | 'scroll_mode'>): string {
  if (visit.scroll_max_pct == null) {
    return visit.scroll_mode === 'none' ? 'Not measurable' : '–'
  }
  return `${visit.scroll_max_pct}%`
}

const UTM_MAX_JSON_CHARS = 2000
const UTM_REFUSED_CHARS = /[\p{Cc}\p{Cs}\p{Cf}\p{Zl}\p{Zp}]/u

function jsonEscapedLength(value: string): number {
  let length = 2
  for (const char of value) {
    const code = char.codePointAt(0) ?? 0
    if (code > 0xffff) length += 12
    else if (code > 0x7e) length += 6
    else length += char === '"' || char === '\\' ? 2 : 1
  }
  return length
}

export function utmLinkProblem(values: Partial<Record<UtmField, string>>): string | null {
  const given = UTM_FIELDS.map((field) => values[field]?.trim() ?? '').filter(Boolean)
  if (given.some((value) => UTM_REFUSED_CHARS.test(value))) {
    return 'Remove invisible or control characters from the labels; the reader would drop them.'
  }
  if (given.reduce((total, value) => total + jsonEscapedLength(value), 0) > UTM_MAX_JSON_CHARS) {
    return 'These labels are too long together; the reader would drop some of them.'
  }
  return null
}

export function utmLinkUrl(base: string, values: Partial<Record<UtmField, string>>): string {
  const params = new URLSearchParams()
  for (const field of UTM_FIELDS) {
    const value = values[field]?.trim()
    if (value) params.set(`utm_${field}`, value)
  }
  const query = params.toString()
  if (!query) return base
  return `${base}${base.includes('?') ? '&' : '?'}${query}`
}
