import { formatNumber, formatUsd } from '../../patterns/numberFormat'
import type { StartedBy } from './api'

export const STARTED_BY_LABELS: Record<StartedBy, string> = {
  person: 'People',
  automated: 'Automated',
  api: 'API',
}

export function fmtN(value: number | null | undefined): string {
  return value == null ? '—' : formatNumber(value)
}

export function pct(part: number, whole: number): number {
  return whole ? Math.round((part / whole) * 100) : 0
}

export const MIN_RATE_COUNT = 10

export function rateCounts(part: number, whole: number): string {
  return `${fmtN(part)} of ${fmtN(whole)}`
}

export function rateValue(part: number, whole: number): string {
  if (!whole) return '—'
  return whole < MIN_RATE_COUNT ? rateCounts(part, whole) : `${pct(part, whole)}%`
}

export function rateText(part: number, whole: number): string {
  if (!whole) return '—'
  if (whole < MIN_RATE_COUNT) return rateCounts(part, whole)
  return `${pct(part, whole)}% · ${rateCounts(part, whole)}`
}

export function fmtMoney(value: number | null | undefined): string {
  if (!value) return '—'
  return formatUsd(value, value < 1 ? 3 : 2)
}

export function fmtTokens(value: number | null | undefined): string {
  if (!value) return '—'
  if (value >= 1e6) return `${formatNumber(value / 1e6, { digits: 1, fixed: true })}M`
  if (value >= 1e3) return `${Math.round(value / 1e3)}k`
  return String(value)
}

export function fmtDistance(value: number | null | undefined): string {
  return value == null ? '—' : formatNumber(value, { digits: 3, fixed: true })
}

export function humanize(value: string | null | undefined, fallback = 'unclassified'): string {
  return value ? value.replace(/_/g, ' ') : fallback
}

export function placementLabel(row: {
  placement?: string | null
  category_name?: string | null
}): string {
  if (row.placement === 'probe') return 'Probe & test'
  return row.category_name ?? 'Unplaced'
}
