import { clock, dayDate } from './moment'
import { pluralize } from './pluralize'

export type CadenceKind = 'daily' | 'weekdays' | 'days' | 'monthly' | 'hourly' | 'after' | 'custom'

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
  { value: 'after', label: 'After the previous run' },
  { value: 'custom', label: 'Custom' },
]

export const DEFAULT_KINDS: readonly CadenceKind[] = [
  'daily',
  'weekdays',
  'days',
  'monthly',
  'hourly',
  'custom',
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

export const DEFAULT_CADENCE: Cadence = { kind: 'daily', n: 1, time: '09:00', days: [1], dom: 1 }

export const pad2 = (n: number): string => String(n).padStart(2, '0')

export function splitClock(hhmm: string): { h: number; m: number } {
  const [h, m] = hhmm.split(':').map(Number)
  return { h: h || 0, m: m || 0 }
}

export function cadenceDays(days: readonly number[]): number[] {
  const out: number[] = []
  for (const day of days) if (day >= 0 && day <= 6 && !out.includes(day)) out.push(day)
  return out.sort((a, b) => a - b)
}

export const isWeekdays = (days: readonly number[]): boolean => days.join(',') === '1,2,3,4,5'

export function parseDow(spec: string): number[] | null {
  if (spec === '1-5') return [1, 2, 3, 4, 5]
  if (!/^[0-6](,[0-6])*$/.test(spec)) return null
  return cadenceDays(spec.split(',').map(Number))
}

export const makeCadence = (fields: Partial<Cadence>): Cadence => ({
  ...DEFAULT_CADENCE,
  days: [...DEFAULT_CADENCE.days],
  ...fields,
})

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
  if (c.kind === 'after') {
    const n = Math.max(1, Math.round(c.n) || 1)
    return `${pluralize(n, 'minute')} after the previous run finishes`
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

export const isClockKind = (kind: CadenceKind): boolean =>
  kind === 'daily' || kind === 'weekdays' || kind === 'days' || kind === 'monthly'

export const zoneName = (zone: string): string => zone.replace(/_/g, ' ')

export function zoneHasDst(now: Date): boolean {
  const year = now.getFullYear()
  return new Date(year, 0, 1).getTimezoneOffset() !== new Date(year, 6, 1).getTimezoneOffset()
}

export const zoneWords = (zone: string): string => (zone ? `(${zoneName(zone)})` : '(your time)')

function knownZones(): readonly string[] {
  try {
    return Intl.supportedValuesOf('timeZone')
  } catch {
    return []
  }
}

export function timeZoneOptions(current: string): { value: string; label: string }[] {
  const names = new Set<string>(['UTC', ...knownZones(), ...(current ? [current] : [])])
  return [...names].sort().map((name) => ({ value: name, label: zoneName(name) }))
}

export function runWhen(at: Date, now: Date): string {
  return `${dayDate(at, now)}, ${clock(at)}`
}
