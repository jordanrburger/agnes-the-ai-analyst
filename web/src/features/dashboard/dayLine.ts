import { daysFrom, toDate } from '../../patterns'
import type { LineFact } from '../../patterns/FactLine'
import type { DayItem } from './dayModel'
import { NEEDS_ID, TASKS_ID, TODAY_ID } from './model'

export const DAY_LINE_FACTS = 3
export const MEETING_SOON_MS = 3 * 60 * 60 * 1000
const MINUTE = 60 * 1000

export interface DayLineInput {
  needs?: number
  meetings?: DayItem[]
  tasks?: DayItem[]
  now?: Date
}

export function untilText(ms: number): string {
  const minutes = Math.max(1, Math.round(ms / MINUTE))
  if (minutes < 60) return `in ${minutes} min`
  const hours = Math.floor(minutes / 60)
  const rest = minutes % 60
  return rest >= 5 ? `in ${hours} h ${rest} min` : `in ${hours} h`
}

function meetingFact(meetings: DayItem[], now: Date): LineFact | null {
  const at = now.getTime()
  const spans = meetings.flatMap((item) => {
    if (item.kind !== 'meeting') return []
    const start = toDate(item.start)?.getTime()
    if (start === undefined) return []
    const end = toDate(item.end)?.getTime() ?? start + 30 * MINUTE
    return end > at && start - at <= MEETING_SOON_MS ? [{ item, start, end }] : []
  })
  const next = spans.sort((a, b) => a.start - b.start)[0]
  if (!next) return null
  const text =
    next.start <= at
      ? `${next.item.title} is on now`
      : `${next.item.title} ${untilText(next.start - at)}`
  return { id: `meeting:${next.item.id}`, text, href: `#${TODAY_ID}` }
}

function overdueFact(tasks: DayItem[], now: Date): LineFact | null {
  const overdue = tasks.filter((item) => {
    if (item.kind !== 'task') return false
    const due = toDate(item.due)
    return !!due && daysFrom(due, now) < 0
  }).length
  if (overdue === 0) return null
  return {
    id: 'tasks:overdue',
    text: overdue === 1 ? '1 overdue task' : `${overdue} overdue tasks`,
    href: `#${TASKS_ID}`,
  }
}

export function dayLine({ needs, meetings, tasks, now = new Date() }: DayLineInput): LineFact[] {
  const facts: (LineFact | null)[] = [
    needs && needs > 0
      ? {
          id: 'needs',
          text: needs === 1 ? '1 thing needs you' : `${needs} things need you`,
          href: `#${NEEDS_ID}`,
        }
      : null,
    meetings ? meetingFact(meetings, now) : null,
    tasks ? overdueFact(tasks, now) : null,
  ]
  return facts.filter((fact): fact is LineFact => fact !== null).slice(0, DAY_LINE_FACTS)
}
