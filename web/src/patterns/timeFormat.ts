import { lookIsNext } from './look'

export type TimestampInput = string | number | Date | null | undefined

const RELATIVE_LIMIT_MS = 7 * 24 * 60 * 60 * 1000

const ZONE_SUFFIX = /(Z|[+-]\d{2}:?\d{2})$/i
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/

export function parseTimestamp(value: TimestampInput): Date | null {
  if (value === null || value === undefined || value === '') return null
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? null : value
  if (typeof value === 'number') {
    const date = new Date(value)
    return Number.isNaN(date.getTime()) ? null : date
  }
  const text = value.trim()
  const spaced = text.replace(' ', 'T')
  const normalized = DATE_ONLY.test(text)
    ? `${text}T00:00:00Z`
    : ZONE_SUFFIX.test(spaced)
      ? spaced
      : `${spaced}Z`
  const date = new Date(normalized)
  return Number.isNaN(date.getTime()) ? null : date
}

const absoluteFormat = new Intl.DateTimeFormat(undefined, {
  dateStyle: 'medium',
  timeStyle: 'short',
})
const dateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium' })
const utcDateFormat = new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeZone: 'UTC' })
const clock = { hour: 'numeric', minute: '2-digit', timeZoneName: 'short' } as const
const utcClock = { ...clock, timeZone: 'UTC' } as const
const exactFormat = new Intl.DateTimeFormat(undefined, {
  ...clock,
  weekday: 'short',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
})
const utcTimeFormat = new Intl.DateTimeFormat(undefined, utcClock)
const utcDayTimeFormat = new Intl.DateTimeFormat(undefined, {
  ...utcClock,
  day: 'numeric',
  month: 'short',
})
const relativeFormat = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })

const monthYearFormat = new Intl.DateTimeFormat(undefined, {
  month: 'long',
  year: 'numeric',
  timeZone: 'UTC',
})

export function formatMonth(value: TimestampInput) {
  const date = parseTimestamp(value)
  return date ? monthYearFormat.format(date) : ''
}

export function formatAbsolute(value: TimestampInput, options: { dateOnly?: boolean } = {}) {
  const date = parseTimestamp(value)
  if (!date) return ''
  if (options.dateOnly)
    return isCalendarDate(value) ? utcDateFormat.format(date) : dateFormat.format(date)
  return absoluteFormat.format(date)
}

const dayFormat = new Intl.DateTimeFormat(undefined, {
  weekday: 'short',
  day: 'numeric',
  month: 'short',
})
const dayYearFormat = new Intl.DateTimeFormat(undefined, {
  weekday: 'short',
  day: 'numeric',
  month: 'short',
  year: 'numeric',
})

export function formatDay(day: Date, now: Date = new Date()) {
  return (day.getFullYear() === now.getFullYear() ? dayFormat : dayYearFormat).format(day)
}

export function formatRelative(value: TimestampInput, now: Date = new Date()) {
  const date = parseTimestamp(value)
  if (!date) return ''
  const seconds = Math.round((date.getTime() - now.getTime()) / 1000)
  const abs = Math.abs(seconds)
  if (abs < 45) return relativeFormat.format(0, 'second')
  if (abs < 3600) return relativeFormat.format(Math.round(seconds / 60), 'minute')
  if (abs < 86400) return relativeFormat.format(Math.round(seconds / 3600), 'hour')
  if (abs < 7 * 86400 || !lookIsNext())
    return relativeFormat.format(Math.round(seconds / 86400), 'day')
  if (abs < 30 * 86400) return relativeFormat.format(Math.round(seconds / (7 * 86400)), 'week')
  if (abs < 365 * 86400) return relativeFormat.format(Math.round(seconds / (30 * 86400)), 'month')
  return relativeFormat.format(Math.round(seconds / (365 * 86400)), 'year')
}

export function isRecent(value: TimestampInput, now: Date = new Date()) {
  const date = parseTimestamp(value)
  if (!date) return false
  return Math.abs(now.getTime() - date.getTime()) < RELATIVE_LIMIT_MS
}

export function formatTimestamp(
  value: TimestampInput,
  options: { mode?: 'auto' | 'absolute' | 'relative'; dateOnly?: boolean; now?: Date } = {},
) {
  const mode = options.mode ?? 'auto'
  if (mode === 'relative') return formatRelative(value, options.now)
  if (mode === 'auto' && !options.dateOnly && isRecent(value, options.now)) {
    return formatRelative(value, options.now)
  }
  return formatAbsolute(value, { dateOnly: options.dateOnly })
}

export function formatExact(value: TimestampInput, options: { dateOnly?: boolean } = {}) {
  const date = parseTimestamp(value)
  if (!date) return ''
  if (options.dateOnly && isCalendarDate(value)) return utcDateFormat.format(date)
  const local = exactFormat.format(date)
  if (date.getTimezoneOffset() === 0) return local
  const utc = (date.getDate() === date.getUTCDate() ? utcTimeFormat : utcDayTimeFormat).format(date)
  return `${local} (${utc})`
}

function isCalendarDate(value: TimestampInput) {
  return typeof value === 'string' && DATE_ONLY.test(value.trim())
}
