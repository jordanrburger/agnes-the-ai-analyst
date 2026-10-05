import type { LedgerKind, PeriodBounds, ReconciliationPeriod } from '../api/reconciliation'
import { utcText } from '../ui'

export interface ReconciliationSearch {
  since?: string
  until?: string
  kind?: LedgerKind
}

export const LEDGER_KINDS: readonly LedgerKind[] = ['topup', 'purchase', 'outflow_unexplained']

export const PRESET_MONTHS = 12

const DATE = /^\d{4}-\d{2}-\d{2}$/

const MONTH_NAMES = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
]

function validDate(value: unknown): value is string {
  if (typeof value !== 'string' || !DATE.test(value)) return false
  const date = new Date(`${value}T00:00:00Z`)
  return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value
}

function isKind(value: unknown): value is LedgerKind {
  return typeof value === 'string' && (LEDGER_KINDS as readonly string[]).includes(value)
}

export function validateReconciliationSearch(raw: Record<string, unknown>): ReconciliationSearch {
  const search: ReconciliationSearch = {}
  if (validDate(raw.since) && validDate(raw.until) && raw.since < raw.until) {
    search.since = raw.since
    search.until = raw.until
  }
  if (isKind(raw.kind)) search.kind = raw.kind
  return search
}

function isoDay(date: Date): string {
  return date.toISOString().slice(0, 10)
}

export function monthBounds(year: number, month: number): PeriodBounds {
  return {
    since: isoDay(new Date(Date.UTC(year, month, 1))),
    until: isoDay(new Date(Date.UTC(year, month + 1, 1))),
  }
}

export function currentMonth(now: Date = new Date()): PeriodBounds {
  return monthBounds(now.getUTCFullYear(), now.getUTCMonth())
}

export function effectivePeriod(search: ReconciliationSearch, now?: Date): PeriodBounds {
  return search.since && search.until
    ? { since: search.since, until: search.until }
    : currentMonth(now)
}

export interface MonthPreset {
  value: string
  label: string
  bounds: PeriodBounds
}

export function monthPresets(now: Date = new Date()): MonthPreset[] {
  return Array.from({ length: PRESET_MONTHS }, (_, back) => {
    const start = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - back, 1))
    const name = `${MONTH_NAMES[start.getUTCMonth()]} ${start.getUTCFullYear()}`
    return {
      value: isoDay(start).slice(0, 7),
      label: back === 0 ? `${name} (to date)` : name,
      bounds: monthBounds(start.getUTCFullYear(), start.getUTCMonth()),
    }
  })
}

export function presetFor(period: PeriodBounds, presets: MonthPreset[]): string {
  const match = presets.find(
    (p) => p.bounds.since === period.since && p.bounds.until === period.until,
  )
  return match ? match.value : CUSTOM
}

export const CUSTOM = 'custom'

export function dayBefore(date: string): string {
  const day = new Date(`${date}T00:00:00Z`)
  day.setUTCDate(day.getUTCDate() - 1)
  return isoDay(day)
}

export function dayAfter(date: string): string {
  const day = new Date(`${date}T00:00:00Z`)
  day.setUTCDate(day.getUTCDate() + 1)
  return isoDay(day)
}

export function completenessText(period: ReconciliationPeriod): string {
  const through = period.reconciled_through ? utcText(period.reconciled_through) : null
  if (period.complete) return `Complete: reconciled through ${through ?? 'the period end'}.`
  if (new Date(period.until) <= new Date(period.as_of))
    return through
      ? `Not complete yet: reconciled through ${through}, before the end of this period.`
      : 'Not complete yet: the period has ended, but reconciliation has not read the chain yet.'
  return through ? `Reconciled through ${through}.` : 'Reconciliation has not read the chain yet.'
}

export function periodText(period: PeriodBounds, complete: boolean): string {
  const last = dayBefore(period.until)
  const range = `${period.since} to ${last}`
  return complete ? `${range}, UTC` : `${range}, UTC, to date`
}
