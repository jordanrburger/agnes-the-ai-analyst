const DAY_MS = 86_400_000
const WEEK_MS = 7 * DAY_MS
const NBSP = ' '

export type MomentInput = Date | string | number | null | undefined

export interface MomentOptions {
  withDay?: boolean
}

export function toDate(input: MomentInput): Date | null {
  if (input === null || input === undefined || input === '') return null
  const at = input instanceof Date ? input : new Date(input)
  return Number.isNaN(at.getTime()) ? null : at
}

const dayStart = (d: Date) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()

export const daysFrom = (at: Date, now: Date) => Math.round((dayStart(at) - dayStart(now)) / DAY_MS)

const weekStart = (at: Date) =>
  new Date(at.getFullYear(), at.getMonth(), at.getDate() - ((at.getDay() + 6) % 7)).getTime()

export const weeksBack = (at: Date, now: Date) =>
  Math.round((weekStart(now) - weekStart(at)) / WEEK_MS)

export function clock(at: Date, locale?: string): string {
  return at
    .toLocaleTimeString(locale, { hour: 'numeric', minute: '2-digit' })
    .replace(/\s+(?=[ap]\.?\s?m\.?$)/i, NBSP)
}

export const weekday = (at: Date) => at.toLocaleDateString(undefined, { weekday: 'short' })

export function shortDate(at: Date, now: Date = new Date()): string {
  return at.toLocaleDateString(
    undefined,
    at.getFullYear() === now.getFullYear()
      ? { month: 'short', day: 'numeric' }
      : { month: 'short', day: 'numeric', year: 'numeric' },
  )
}

export function calendarDay(value: string | null | undefined): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value ?? '')
  if (!match) return null
  return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]))
}

const sameYear = (at: Date, now: Date) => at.getFullYear() === now.getFullYear()

export function dayDate(at: Date, now: Date = new Date()): string {
  return at.toLocaleDateString(
    undefined,
    sameYear(at, now)
      ? { weekday: 'short', month: 'short', day: 'numeric' }
      : { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' },
  )
}

export function dayRange(start: Date, end: Date, now: Date = new Date()): string {
  if (daysFrom(end, start) <= 0) return dayDate(start, now)
  return new Intl.DateTimeFormat(
    undefined,
    sameYear(start, now) && sameYear(end, now)
      ? { month: 'short', day: 'numeric' }
      : { month: 'short', day: 'numeric', year: 'numeric' },
  ).formatRange(start, end)
}

export function dateTime(input: MomentInput, now: Date = new Date()): string {
  const at = toDate(input)
  return at ? `${shortDate(at, now)}, ${clock(at)}` : ''
}

export function momentText(
  input: MomentInput,
  now: Date = new Date(),
  { withDay = false }: MomentOptions = {},
): string {
  const at = toDate(input)
  if (!at) return ''
  const days = daysFrom(at, now)
  if (days >= 0 || (days === -1 && !withDay)) return clock(at)
  if (weeksBack(at, now) <= 1) return `${weekday(at)} ${clock(at)}`
  return shortDate(at, now)
}

export function dayAndClock(input: MomentInput, now: Date = new Date()): string {
  const at = toDate(input)
  if (!at) return ''
  const days = daysFrom(at, now)
  if (days === 0) return clock(at)
  if (days === -1) return `Yesterday ${clock(at)}`
  if (days > -7) return `${weekday(at)} ${clock(at)}`
  return shortDate(at, now)
}

export function relativeAgo(input: MomentInput, now: Date = new Date()): string {
  const at = toDate(input)
  if (!at) return ''
  const gap = now.getTime() - at.getTime()
  if (gap >= WEEK_MS) return shortDate(at, now)
  const minutes = Math.floor(Math.max(0, gap) / 60_000)
  if (minutes < 1) return 'just now'
  if (minutes < 60) return `${minutes}${NBSP}min ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours}${NBSP}h ago`
  const days = Math.floor(hours / 24)
  return days === 1 ? 'yesterday' : `${days}${NBSP}days ago`
}

export function periodLabel(input: MomentInput, now: Date = new Date()): string {
  const at = toDate(input)
  if (!at) return 'Earlier'
  const days = daysFrom(at, now)
  if (days >= 0) return 'Today'
  if (days === -1) return 'Yesterday'
  const weeks = weeksBack(at, now)
  if (weeks <= 0) return 'This week'
  if (weeks === 1) return 'Last week'
  const month = at.toLocaleDateString(undefined, { month: 'long' })
  return at.getFullYear() === now.getFullYear() ? month : `${month} ${at.getFullYear()}`
}

export function recencyLabel(input: MomentInput, now: Date = new Date()): string {
  const at = toDate(input)
  if (!at) return 'Earlier'
  const days = daysFrom(at, now)
  if (days >= 0) return 'Today'
  if (days === -1) return 'Yesterday'
  if (weeksBack(at, now) <= 0) return 'Earlier this week'
  const sameYear = at.getFullYear() === now.getFullYear()
  if (sameYear && at.getMonth() === now.getMonth()) return 'Earlier this month'
  const month = at.toLocaleDateString(undefined, { month: 'long' })
  return sameYear ? month : `${month} ${at.getFullYear()}`
}

export interface Period<T> {
  label: string
  items: T[]
}

export function groupByPeriod<T>(
  items: readonly T[],
  momentOf: (item: T) => MomentInput,
  now: Date = new Date(),
  labelOf: (input: MomentInput, now: Date) => string = periodLabel,
): Period<T>[] {
  const periods: Period<T>[] = []
  for (const item of items) {
    const label = labelOf(momentOf(item), now)
    const last = periods[periods.length - 1]
    if (last && last.label === label) last.items.push(item)
    else periods.push({ label, items: [item] })
  }
  return periods
}

export function durationText(ms: number): string {
  const minute = 60_000
  const hour = 60 * minute
  const day = 24 * hour
  if (ms < minute) return 'under a minute'
  if (ms < hour) return `${Math.floor(ms / minute)}${NBSP}min`
  if (ms < day) {
    const minutes = Math.floor((ms % hour) / minute)
    const hours = `${Math.floor(ms / hour)}${NBSP}h`
    return minutes > 0 ? `${hours} ${minutes}${NBSP}min` : hours
  }
  const hours = Math.floor((ms % day) / hour)
  const days = `${Math.floor(ms / day)}${NBSP}d`
  return hours > 0 ? `${days} ${hours}${NBSP}h` : days
}

export function sinceWord(input: MomentInput, now: Date = new Date()): string {
  const at = toDate(input)
  if (!at) return 'earlier'
  const days = daysFrom(at, now)
  if (days >= 0) return 'today'
  if (days === -1) return 'yesterday'
  if (days > -7) return weekday(at)
  return shortDate(at, now)
}

export function localTimeZone(): string {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || ''
  } catch {
    return ''
  }
}
