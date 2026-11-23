import { clock, pluralize, weekday, type IndexGroup } from '../../patterns'
import { scheduleText } from './present'
import type { BuiltInJob } from './types'

export const MAINTENANCE = 'Maintenance'

const EVERY = /^every (\d+)([mh])$/
const CRON_WEEKLY = /^cron (\d{1,2}) (\d{1,2}) \* \* ([0-6])$/
const CRON_DAILY = /^cron (\d{1,2}) (\d{1,2}) \* \* \*$/
const DAILY = /^daily ((?:\d{1,2}:\d{2})(?:,\s*\d{1,2}:\d{2})*)$/

function utcClock(time: string, now: Date): string {
  const [hours, minutes] = time.split(':').map(Number) as [number, number]
  const at = new Date(
    Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate(), hours, minutes),
  )
  return clock(at)
}

function nextUtcWeekday(day: number, hours: number, minutes: number, now: Date): Date {
  const ahead = (day - now.getUTCDay() + 7) % 7
  const slot = (days: number) =>
    new Date(
      Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + days, hours, minutes),
    )
  const thisWeek = slot(ahead)
  return thisWeek.getTime() > now.getTime() ? thisWeek : slot(ahead + 7)
}

function joined(items: string[]): string {
  if (items.length < 2) return items.join('')
  return `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`
}

export function jobScheduleText(schedule: string, now: Date = new Date()): string {
  const text = schedule.trim()
  const every = EVERY.exec(text)
  if (every) {
    const count = Number(every[1])
    if (every[2] === 'm')
      return count === 1 ? 'Every minute' : `Every ${pluralize(count, 'minute')}`
    if (count === 1) return 'Every hour'
    if (count === 24) return 'Every day'
    return `Every ${pluralize(count, 'hour')}`
  }
  const daily = DAILY.exec(text)
  if (daily) {
    const times = daily[1]!.split(',').map((t) => utcClock(t.trim(), now))
    return `Every day at ${joined(times)}`
  }
  const cronDaily = CRON_DAILY.exec(text)
  if (cronDaily) {
    const minute = cronDaily[1]!.padStart(2, '0')
    return `Every day at ${utcClock(`${cronDaily[2]}:${minute}`, now)}`
  }
  const cronWeekly = CRON_WEEKLY.exec(text)
  if (cronWeekly) {
    const at = nextUtcWeekday(
      Number(cronWeekly[3]),
      Number(cronWeekly[2]),
      Number(cronWeekly[1]),
      now,
    )
    return `Every ${weekday(at)} at ${clock(at)}`
  }
  if (text.startsWith('cron ')) {
    const words = scheduleText(text)
    return words.charAt(0).toUpperCase() + words.slice(1)
  }
  return text
}

export function jobFailed(row: BuiltInJob): boolean {
  return row.last_result?.state === 'failed' || row.problem != null
}

export function jobSearchText(row: BuiltInJob): string[] {
  return [row.label, row.name, row.area, row.kind ?? '']
}

export type ServiceOrder = 'name' | 'recent'

export const SERVICE_ORDERS: readonly { value: ServiceOrder; label: string }[] = [
  { value: 'name', label: 'Name' },
  { value: 'recent', label: 'Most recent' },
]

function lastRun(row: BuiltInJob): number {
  const at = row.last_run_at ?? row.last_result?.at
  return at ? Date.parse(at) : 0
}

export function jobGroups(
  rows: BuiltInJob[],
  order: ServiceOrder = 'name',
): IndexGroup<BuiltInJob>[] {
  const groups = new Map<string, BuiltInJob[]>()
  for (const row of rows) groups.set(row.area, [...(groups.get(row.area) ?? []), row])
  const compare =
    order === 'recent'
      ? (a: BuiltInJob, b: BuiltInJob) => lastRun(b) - lastRun(a)
      : (a: BuiltInJob, b: BuiltInJob) => a.label.localeCompare(b.label)
  return [...groups.entries()].map(([area, members]) => ({
    key: area,
    label: area,
    rows: [...members].sort(compare),
  }))
}

export function failureText(error: string | null | undefined): string {
  const text = (error ?? '').trim()
  return text === '' ? 'No details were recorded.' : text
}
