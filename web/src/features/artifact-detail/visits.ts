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
  return utm.content || utm.campaign || utm.source || '–'
}

export function scrollText(visit: Pick<Visit, 'scroll_max_pct' | 'scroll_mode'>): string {
  if (visit.scroll_max_pct == null) {
    return visit.scroll_mode === 'none' ? 'Not measurable' : '–'
  }
  return `${visit.scroll_max_pct}%`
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
