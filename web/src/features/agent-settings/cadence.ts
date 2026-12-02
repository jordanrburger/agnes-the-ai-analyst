import {
  cadenceDays,
  cadenceWords,
  clockWords,
  isWeekdays,
  makeCadence as cadence,
  pad2,
  parseDow,
  splitClock,
  zoneHasDst,
  zoneWords,
  type Cadence,
} from '../../patterns/cadence'

interface Clock {
  h: number
  m: number
  shift: number
}

const dayNumber = (year: number, month: number, day: number): number =>
  Date.UTC(year, month, day) / 86_400_000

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

const shiftDays = (days: readonly number[], by: number): number[] =>
  cadenceDays(days.map((day) => (day + by + 7) % 7))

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
  if (c.kind === 'custom' || c.kind === 'after') return null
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
