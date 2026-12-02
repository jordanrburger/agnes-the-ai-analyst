import {
  cadenceDays,
  cadenceWords,
  isClockKind,
  isWeekdays,
  makeCadence,
  parseDow,
  splitClock,
  pad2,
  zoneHasDst,
  zoneName,
  type Cadence,
  type CadenceKind,
} from '../../patterns/cadence'
import { localTimeZone } from '../../patterns/moment'

export interface ScheduleValue {
  schedule: string
  timezone: string
}

export const WORKFLOW_KINDS: readonly CadenceKind[] = [
  'daily',
  'weekdays',
  'days',
  'monthly',
  'hourly',
  'after',
  'custom',
]

export const PERSON_AFTER_MIN = 15
export const INSTANCE_AFTER_MIN = 1

const HOURLY = /^every (\d+)h$/
const AFTER = /^after (\d+)([mh])$/
const CRON = /^cron (\d{1,2}) (\d{1,2}) (\S+) \* (\S+)$/

export const isCron = (text: string): boolean => /^cron\s/.test(text.trim())

export function composeWorkflowSchedule(c: Cadence): string | null {
  if (c.kind === 'custom') return null
  if (c.kind === 'hourly') return `every ${Math.max(1, Math.min(23, Math.round(c.n) || 1))}h`
  if (c.kind === 'after') {
    const minutes = Math.max(1, Math.round(c.n) || 1)
    return minutes % 60 === 0 ? `after ${minutes / 60}h` : `after ${minutes}m`
  }
  const { h, m } = splitClock(c.time)
  if (c.kind === 'daily') return `cron ${m} ${h} * * *`
  if (c.kind === 'weekdays' || c.kind === 'days') {
    const days = c.kind === 'weekdays' ? [1, 2, 3, 4, 5] : cadenceDays(c.days)
    if (!days.length) return null
    if (days.length === 7) return `cron ${m} ${h} * * *`
    return `cron ${m} ${h} * * ${isWeekdays(days) ? '1-5' : days.join(',')}`
  }
  const dom = Math.round(c.dom) || 0
  if (dom < 1 || dom > 28) return null
  return `cron ${m} ${h} ${dom} * *`
}

function clockOf(hour: string, minute: string): string | null {
  const h = Number(hour)
  const m = Number(minute)
  return h <= 23 && m <= 59 ? `${pad2(h)}:${pad2(m)}` : null
}

export function parseWorkflowSchedule(text: string): Cadence {
  const trimmed = text.trim()
  if (!trimmed) return makeCadence({})
  const hourly = HOURLY.exec(trimmed)
  if (hourly) {
    const n = Number(hourly[1])
    return n >= 1 && n <= 23 ? makeCadence({ kind: 'hourly', n }) : makeCadence({ kind: 'custom' })
  }
  const after = AFTER.exec(trimmed)
  if (after) {
    const minutes = Number(after[1]) * (after[2] === 'h' ? 60 : 1)
    return minutes >= 1
      ? makeCadence({ kind: 'after', n: minutes })
      : makeCadence({ kind: 'custom' })
  }
  const cron = CRON.exec(trimmed)
  const time = cron ? clockOf(cron[2]!, cron[1]!) : null
  let out: Cadence | null = null
  if (cron && time) {
    const [, , , dom, dow] = cron
    if (dom === '*' && dow === '*') out = makeCadence({ kind: 'daily', time })
    else if (dom === '*') {
      const days = parseDow(dow!)
      if (days)
        out = isWeekdays(days)
          ? makeCadence({ kind: 'weekdays', time })
          : makeCadence({ kind: 'days', time, days })
    } else if (dow === '*' && /^\d{1,2}$/.test(dom!))
      out = makeCadence({ kind: 'monthly', time, dom: Number(dom) })
  }
  if (!out || composeWorkflowSchedule(out) !== trimmed) return makeCadence({ kind: 'custom' })
  return out
}

export function scheduleValue(value: ScheduleValue): string {
  return JSON.stringify({ schedule: value.schedule, timezone: value.timezone })
}

export function readScheduleValue(text: string): ScheduleValue | null {
  if (!text) return null
  try {
    const parsed = JSON.parse(text) as unknown
    if (typeof parsed !== 'object' || parsed === null) return null
    const { schedule, timezone } = parsed as Record<string, unknown>
    return {
      schedule: typeof schedule === 'string' ? schedule : '',
      timezone: typeof timezone === 'string' ? timezone : '',
    }
  } catch {
    return null
  }
}

export function defaultSchedule(): ScheduleValue {
  return {
    schedule: composeWorkflowSchedule(makeCadence({ kind: 'weekdays' })) ?? '',
    timezone: localTimeZone(),
  }
}

export function scheduleTrigger(value: ScheduleValue): { schedule: string; timezone?: string } {
  const schedule = value.schedule.trim()
  return isCron(schedule) && value.timezone ? { schedule, timezone: value.timezone } : { schedule }
}

export function zoneLabel(timezone: string): string {
  return timezone ? zoneName(timezone) : 'UTC'
}

export function zoneTime(timezone: string): string {
  return timezone ? `${zoneName(timezone)} time` : 'UTC'
}

const DAY_FIRST = /^(Sundays|Mondays|Tuesdays|Wednesdays|Thursdays|Fridays|Saturdays)\b/

export function clockScheduleWords(schedule: string, timezone: string): string | null {
  const cadence = parseWorkflowSchedule(schedule)
  if (!isClockKind(cadence.kind)) return null
  const words = cadenceWords(cadence)
  const tail = DAY_FIRST.test(words) ? words : words.charAt(0).toLowerCase() + words.slice(1)
  return `${tail}, ${zoneTime(timezone)}`
}

export function scheduleProblem(c: Cadence): string {
  if (c.kind === 'days' && !cadenceDays(c.days).length) return 'Pick at least one day.'
  if (c.kind === 'monthly') return 'Pick a day from 1 to 28, so it runs every month.'
  return ''
}

export function schedulePreview(
  c: Cadence,
  timezone: string,
  hasTimeLimit: boolean,
  now: Date = new Date(),
): string {
  if (composeWorkflowSchedule(c) === null) return scheduleProblem(c)
  const words = cadenceWords(c)
  if (c.kind === 'hourly') return `${words}, counted from when the workflow is turned on.`
  if (c.kind === 'after')
    return hasTimeLimit
      ? `Starts ${words.charAt(0).toLowerCase()}${words.slice(1)}.`
      : `Starts ${words.charAt(0).toLowerCase()}${words.slice(1)}. It needs a time limit: set one in Workflow settings.`
  if (!timezone)
    return zoneHasDst(now)
      ? `${words}, UTC. On your clock it moves by an hour when the clocks change; pick a time zone to keep it.`
      : `${words}, UTC.`
  return `${words}, ${zoneTime(timezone)}. It keeps this time when the clocks change.`
}
