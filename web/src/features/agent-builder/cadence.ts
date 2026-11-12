import { clock } from '../../patterns'

export type CadenceKind = 'daily' | 'weekdays' | 'days' | 'monthly' | 'hourly' | 'custom'

export interface Cadence {
  kind: CadenceKind
  n: number
  time: string
  days: number[]
  dom: number
}

export const CADENCE_KINDS: readonly { value: CadenceKind; label: string }[] = [
  { value: 'daily', label: 'Every day' },
  { value: 'weekdays', label: 'Weekdays' },
  { value: 'days', label: 'Selected days' },
  { value: 'monthly', label: 'Monthly' },
  { value: 'hourly', label: 'Every few hours' },
  { value: 'custom', label: 'Custom (cron)' },
]

export const isCadenceKind = (value: string): value is CadenceKind =>
  CADENCE_KINDS.some((kind) => kind.value === value)

export const DAY_NAMES = [
  'Sunday',
  'Monday',
  'Tuesday',
  'Wednesday',
  'Thursday',
  'Friday',
  'Saturday',
] as const

export const WEEK_ORDER = [1, 2, 3, 4, 5, 6, 0] as const

const DEFAULT: Cadence = { kind: 'daily', n: 1, time: '09:00', days: [1], dom: 1 }

const pad2 = (n: number): string => String(n).padStart(2, '0')

interface Clock {
  h: number
  m: number
  shift: number
}

const dayNumber = (year: number, month: number, day: number): number =>
  Date.UTC(year, month, day) / 86_400_000

function splitClock(hhmm: string): { h: number; m: number } {
  const [h, m] = hhmm.split(':').map(Number)
  return { h: h || 0, m: m || 0 }
}

export function toUtcClock(hhmm: string, now: Date): Clock {
  const { h, m } = splitClock(hhmm)
  const at = new Date(now.getTime())
  at.setHours(h, m, 0, 0)
  return {
    h: at.getUTCHours(),
    m: at.getUTCMinutes(),
    shift:
      dayNumber(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate()) -
      dayNumber(at.getFullYear(), at.getMonth(), at.getDate()),
  }
}

export function toLocalClock(h: number, m: number, now: Date): { time: string; shift: number } {
  const at = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), h, m))
  return {
    time: `${pad2(at.getHours())}:${pad2(at.getMinutes())}`,
    shift:
      dayNumber(at.getFullYear(), at.getMonth(), at.getDate()) -
      dayNumber(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate()),
  }
}

export function cadenceDays(days: readonly number[]): number[] {
  const out: number[] = []
  for (const day of days) if (day >= 0 && day <= 6 && !out.includes(day)) out.push(day)
  return out.sort((a, b) => a - b)
}

const shiftDays = (days: readonly number[], by: number): number[] =>
  cadenceDays(days.map((day) => (day + by + 7) % 7))

const isWeekdays = (days: readonly number[]): boolean => days.join(',') === '1,2,3,4,5'

function parseDow(spec: string): number[] | null {
  if (spec === '1-5') return [1, 2, 3, 4, 5]
  if (!/^[0-6](,[0-6])*$/.test(spec)) return null
  return cadenceDays(spec.split(',').map(Number))
}

const cadence = (fields: Partial<Cadence>): Cadence => ({
  ...DEFAULT,
  days: [...DEFAULT.days],
  ...fields,
})

export function parseCadence(expr: string, asWritten: boolean, now: Date): Cadence {
  const read = asWritten
    ? (h: number, m: number) => ({ time: `${pad2(h)}:${pad2(m)}`, shift: 0 })
    : (h: number, m: number) => toLocalClock(h, m, now)
  const text = expr.trim()
  if (!text) return cadence({})
  let out: Cadence | null = null
  const hourly = /^every (\d+)h$/.exec(text)
  const daily = /^daily (\d{2}):(\d{2})$/.exec(text)
  const weekly = /^cron (\d{1,2}) (\d{1,2}) \* \* (\S+)$/.exec(text)
  const monthly = /^cron (\d{1,2}) (\d{1,2}) (\d{1,2}) \* \*$/.exec(text)
  const dow = weekly ? parseDow(weekly[3] ?? '') : null
  if (hourly && Number(hourly[1]) >= 1 && Number(hourly[1]) <= 23) {
    out = cadence({ kind: 'hourly', n: Number(hourly[1]) })
  } else if (daily) {
    out = cadence({ kind: 'daily', time: read(Number(daily[1]), Number(daily[2])).time })
  } else if (weekly && dow) {
    const at = read(Number(weekly[2]), Number(weekly[1]))
    const local = shiftDays(dow, at.shift)
    out = cadence(
      isWeekdays(local)
        ? { kind: 'weekdays', time: at.time }
        : { kind: 'days', time: at.time, days: local },
    )
  } else if (monthly) {
    const at = read(Number(monthly[2]), Number(monthly[1]))
    out = cadence({ kind: 'monthly', time: at.time, dom: Number(monthly[3]) + at.shift })
  }
  if (!out || (!asWritten && composeCadence(out, false, now) !== text))
    return cadence({ kind: 'custom' })
  return out
}

export function composeCadence(c: Cadence, zoned: boolean, now: Date): string | null {
  if (c.kind === 'hourly') return `every ${Math.max(1, Math.min(23, Math.round(c.n) || 1))}h`
  if (c.kind === 'custom') return null
  const at = zoned ? { ...splitClock(c.time), shift: 0 } : toUtcClock(c.time, now)
  const daily = `daily ${pad2(at.h)}:${pad2(at.m)}`
  if (c.kind === 'daily') return daily
  if (c.kind === 'weekdays' || c.kind === 'days') {
    const local = c.kind === 'weekdays' ? [1, 2, 3, 4, 5] : cadenceDays(c.days)
    if (!local.length) return null
    if (local.length === 7) return daily
    const utc = shiftDays(local, at.shift)
    return `cron ${at.m} ${at.h} * * ${isWeekdays(utc) ? '1-5' : utc.join(',')}`
  }
  const dom = Math.round(c.dom) || 0
  const day = dom + at.shift
  if (dom < 1 || dom > 28 || day < 1 || day > 28) return null
  return `cron ${at.m} ${at.h} ${day} * *`
}

export function cadenceProblem(c: Cadence): string {
  if (c.kind === 'days' && !cadenceDays(c.days).length) return 'Pick at least one day.'
  if (c.kind === 'monthly') {
    const dom = Math.round(c.dom) || 0
    if (dom < 1 || dom > 28) return 'Pick a day from 1 to 28, so it runs every month.'
    return 'At this time the run falls on another day of the month in UTC, where schedules run. Pick a different time, or use Custom.'
  }
  return ''
}

export function clockWords(hhmm: string): string {
  const { h, m } = splitClock(hhmm)
  return clock(new Date(2000, 0, 1, h, m))
}

const ORDINAL_SUFFIX: Readonly<Record<number, string>> = { 1: 'st', 2: 'nd', 3: 'rd' }

function ordinal(n: number): string {
  if (n % 100 >= 10 && n % 100 <= 20) return `${n}th`
  return `${n}${ORDINAL_SUFFIX[n % 10] ?? 'th'}`
}

export const andList = (parts: readonly string[]): string =>
  parts.length < 2
    ? parts.join('')
    : `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`

export function cadenceWords(c: Cadence): string {
  if (c.kind === 'hourly') {
    const n = Math.max(1, Math.min(23, Math.round(c.n) || 1))
    return n === 1 ? 'Every hour' : `Every ${n} hours`
  }
  const at = ` at ${clockWords(c.time)}`
  if (c.kind === 'daily') return `Every day${at}`
  if (c.kind === 'weekdays') return `Weekdays${at}`
  if (c.kind === 'days') {
    const days = cadenceDays(c.days)
    if (days.length === 7) return `Every day${at}`
    if (isWeekdays(days)) return `Weekdays${at}`
    const names = WEEK_ORDER.filter((day) => days.includes(day)).map((day) => `${DAY_NAMES[day]}s`)
    return names.length ? `${andList(names)}${at}` : ''
  }
  if (c.kind === 'monthly') return `Monthly on the ${ordinal(Math.round(c.dom) || 1)}${at}`
  return ''
}

const UTC_TIMES = /((?:\d{2}:\d{2})(?:(?:, | and )\d{2}:\d{2})*) UTC/

export function localLabel(label: string, now: Date): string {
  const found = UTC_TIMES.exec(label)
  if (!found) return label
  let shift = 0
  const times = (found[1] ?? '').replace(/(\d{2}):(\d{2})/g, (_, h: string, m: string) => {
    const local = toLocalClock(Number(h), Number(m), now)
    if (local.shift) shift = local.shift
    return clockWords(local.time)
  })
  const day = shift > 0 ? ' (next day your time)' : shift < 0 ? ' (previous day your time)' : ''
  return label.replace(found[0], times) + day
}

export interface CadenceSource {
  schedule: string
  timezone?: string | null
  schedule_label?: string | null
}

export function scheduleCadenceText(s: CadenceSource, now: Date): string {
  const parsed = parseCadence(s.schedule, !!s.timezone, now)
  if (parsed.kind !== 'custom')
    return s.timezone && parsed.kind !== 'hourly'
      ? `${cadenceWords(parsed)} ${s.timezone}`
      : cadenceWords(parsed)
  if (s.schedule_label && s.schedule_label !== s.schedule) return localLabel(s.schedule_label, now)
  return ''
}

export const zoneWords = (zone: string): string => (zone ? `(${zone})` : '(your time)')

export function zoneHasDst(now: Date): boolean {
  const year = now.getFullYear()
  return new Date(year, 0, 1).getTimezoneOffset() !== new Date(year, 6, 1).getTimezoneOffset()
}

export const DST_WARNING =
  'Schedules run on UTC, so after a daylight-saving change it runs an hour earlier or later on your clock. Edit it to move it back.'

export function cadencePreview(c: Cadence, timezone: string, zone: string, now: Date): string {
  if (!composeCadence(c, !!timezone, now)) return cadenceProblem(c)
  const words = cadenceWords(c)
  if (c.kind === 'hourly') return `${words}.`
  if (timezone)
    return `${words} ${zoneWords(zone)}. It keeps this time after daylight-saving changes.`
  const utc = toUtcClock(c.time, now)
  const saved = `${words} ${zoneWords(zone)}. Saved as ${pad2(utc.h)}:${pad2(utc.m)} UTC.`
  return zoneHasDst(now) ? `${saved} ${DST_WARNING}` : saved
}
