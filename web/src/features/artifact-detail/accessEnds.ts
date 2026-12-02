import { ApiError } from '../../api/errors'
import { formatAbsolute, formatDay, formatExact } from '../../patterns/timeFormat'

const pad = (value: number, width = 2) => String(value).padStart(width, '0')

export function offsetInstant(moment: Date): string {
  const offset = -moment.getTimezoneOffset()
  const sign = offset < 0 ? '-' : '+'
  const abs = Math.abs(offset)
  return (
    `${pad(moment.getFullYear(), 4)}-${pad(moment.getMonth() + 1)}-${pad(moment.getDate())}` +
    `T${pad(moment.getHours())}:${pad(moment.getMinutes())}:${pad(moment.getSeconds())}` +
    `${sign}${pad(Math.floor(abs / 60))}:${pad(abs % 60)}`
  )
}

export function endFromDay(day: Date): string {
  return offsetInstant(new Date(day.getFullYear(), day.getMonth(), day.getDate() + 1, 0, 0, 0, 0))
}

export function isLocalMidnight(instant: string): boolean {
  const moment = new Date(instant)
  return (
    !Number.isNaN(moment.getTime()) &&
    moment.getHours() === 0 &&
    moment.getMinutes() === 0 &&
    moment.getSeconds() === 0 &&
    moment.getMilliseconds() === 0
  )
}

export function dayOfEnd(instant: string | null | undefined): Date | null {
  if (!instant) return null
  const moment = new Date(Date.parse(instant) - 1)
  return Number.isNaN(moment.getTime())
    ? null
    : new Date(moment.getFullYear(), moment.getMonth(), moment.getDate())
}

export function sameEnd(a: string | null | undefined, b: string | null | undefined): boolean {
  if (!a || !b) return !a && !b
  return Date.parse(a) === Date.parse(b)
}

export function endText(instant: string): string {
  return isLocalMidnight(instant)
    ? formatExact(new Date(Date.parse(instant) - 60_000))
    : formatExact(instant)
}

export const endedText = (instant: string): string => `Ended on ${endText(instant)}`

export const END_REMINDER_HOURS = 72

export function hasEnded(instant: string | null | undefined, now = Date.now()): boolean {
  if (!instant) return false
  const at = Date.parse(instant)
  return Number.isFinite(at) && at <= now
}

export function endsSoon(instant: string | null | undefined, now = Date.now()): boolean {
  if (!instant) return false
  const at = Date.parse(instant)
  return Number.isFinite(at) && at > now && at - now <= END_REMINDER_HOURS * 3_600_000
}

export function lastDayText(instant: string): string {
  return formatAbsolute(dayOfEnd(instant), { dateOnly: true })
}

export const untilText = (instant: string): string => `Until ${lastDayText(instant)}`

export const accessEndedText = (instant: string): string => `Access ended ${lastDayText(instant)}`

export function extendsEnd(
  held: string | null | undefined,
  wanted: string | null | undefined,
): boolean {
  if (!held) return false
  if (!wanted) return true
  return Date.parse(wanted) > Date.parse(held)
}

export function lastDayBefore(instant: string): Date | null {
  const moment = new Date(instant)
  if (Number.isNaN(moment.getTime())) return null
  return new Date(moment.getFullYear(), moment.getMonth(), moment.getDate() - 1)
}

export type EndChange = string | null | undefined

export function endChange(
  saved: string | null | undefined,
  wanted: string | null | undefined,
): EndChange {
  if (sameEnd(saved, wanted)) return undefined
  return wanted ? wanted : null
}

const CODES: Record<string, string> = {
  invalid_access_end: 'Pick a valid date.',
  access_end_in_past: 'Pick a date that is still ahead.',
  access_end_without_access:
    'Share with this target first. An access end date needs access to end.',
  access_end_owner_only: 'Only the owner or an admin can change an access end date.',
}

export function endErrorCode(error: unknown): string | undefined {
  if (!(error instanceof ApiError)) return undefined
  const detail = error.detail
  const nested =
    detail && typeof detail === 'object' ? (detail as { error?: unknown }).error : undefined
  const code = error.code ?? (typeof nested === 'string' ? nested : undefined)
  return code && code in CODES ? code : undefined
}

export const endErrorMessage = (code: string): string => CODES[code] ?? 'Could not save the date.'

const SUNDAY_FIRST = new Set(['US', 'CA', 'MX', 'BR', 'JP', 'KR', 'IL', 'PH', 'TW', 'HK', 'ZA'])

export function weekStartFor(language: string | undefined): 0 | 1 | 6 {
  try {
    const locale = new Intl.Locale(language || 'en-US') as Intl.Locale & {
      getWeekInfo?: () => { firstDay: number }
      weekInfo?: { firstDay: number }
    }
    const first = (locale.getWeekInfo?.() ?? locale.weekInfo)?.firstDay
    if (first === 7) return 0
    if (first === 6) return 6
    if (first === 1) return 1
    const region = locale.maximize().region ?? ''
    return SUNDAY_FIRST.has(region) ? 0 : 1
  } catch {
    return 1
  }
}

export interface EndPreset {
  label: string
  day: Date
}

export function endPresets(today: Date, last: Date | null = null): EndPreset[] {
  const at = (days: number) =>
    new Date(today.getFullYear(), today.getMonth(), today.getDate() + days)
  const toFriday = (5 - today.getDay() + 7) % 7
  const presets: EndPreset[] = [{ label: 'Tomorrow', day: at(1) }]
  if (toFriday > 1) presets.push({ label: 'Friday', day: at(toFriday) })
  presets.push({ label: 'In a week', day: at(7) }, { label: 'In 30 days', day: at(30) })
  return presets.filter((preset) => !last || preset.day <= last)
}

function endDayText(instant: string): string | null {
  if (!isLocalMidnight(instant)) return null
  const day = dayOfEnd(instant)
  return day ? formatDay(day) : null
}

export function endOfDayText(instant: string): string | null {
  const day = endDayText(instant)
  return day ? `Ends at the end of ${day}` : null
}

export function endSavedText(name: string, endsAt: string | null): string {
  if (!endsAt) return `Access for ${name} no longer ends.`
  const day = endDayText(endsAt)
  return day
    ? `Access for ${name} ends at the end of ${day}.`
    : `Access for ${name} ends ${endText(endsAt)}.`
}
