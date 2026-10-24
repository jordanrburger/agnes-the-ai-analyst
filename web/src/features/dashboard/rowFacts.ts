import { clock, daysFrom, toDate } from '../../patterns'
import type { DayItem, MeetingTime } from './dayModel'

export type RowFactTone = 'now' | 'late' | 'related'

export interface RowFact {
  label: string
  tone: RowFactTone
  due?: boolean
}

type Meeting = Extract<DayItem, { kind: 'meeting' }>
type Task = Extract<DayItem, { kind: 'task' }>

const MINUTE = 60_000
export const STARTS_SOON_MS = 60 * MINUTE
export const SHORT_MEETING_MS = 5 * MINUTE
const FALLBACK_MS = 30 * MINUTE

function span(at: MeetingTime): { start: number; end: number } | null {
  const start = toDate(at.start)?.getTime()
  if (start === undefined) return null
  return { start, end: toDate(at.end)?.getTime() ?? start + FALLBACK_MS }
}

export function meetingFact(item: Meeting, now: Date): RowFact | null {
  const time = item.allDay ? null : span(item)
  if (!time) return null
  const at = now.getTime()
  if (time.start <= at && at < time.end) return { label: 'On now', tone: 'now' }
  const wait = time.start - at
  if (wait > 0 && wait <= STARTS_SOON_MS)
    return { label: `Starts in ${Math.max(1, Math.round(wait / MINUTE))} min`, tone: 'now' }
  return null
}

export function taskFact(item: Task, now: Date): RowFact | null {
  if (item.status === 'blocked') return { label: 'Blocked', tone: 'late' }
  const due = toDate(item.due)
  if (due && daysFrom(due, now) < 0) return { label: 'Overdue', tone: 'late', due: true }
  if (due && daysFrom(due, now) === 0) return { label: 'Due today', tone: 'now', due: true }
  const at = now.getTime()
  const meeting = (item.mentions ?? [])
    .map(span)
    .filter((s): s is { start: number; end: number } => !!s && s.end > at)
    .sort((a, b) => a.start - b.start)[0]
  return meeting
    ? { label: `In the ${clock(new Date(meeting.start))} meeting`, tone: 'related' }
    : null
}

export function canPrepare(item: Meeting, now: Date): boolean {
  if (item.allDay || (item.about?.attendees?.length ?? 0) === 0) return false
  const time = span(item)
  if (!time || time.end <= now.getTime()) return false
  return !item.end || time.end - time.start > SHORT_MEETING_MS
}

export function nextToPrepare(items: DayItem[], now: Date): string | undefined {
  return items
    .flatMap((item) => (item.kind === 'meeting' && canPrepare(item, now) ? [item] : []))
    .sort((a, b) => (span(a)?.start ?? 0) - (span(b)?.start ?? 0))[0]?.id
}
