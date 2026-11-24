import { formatNumber } from '../../patterns/numberFormat'
import { daysFrom, toDate } from '../../patterns'
import type { LineFact } from '../../patterns/FactLine'
import type { HomePin } from './api'
import type { DayItem } from './dayModel'
import { NEEDS_ID, NUMBERS_ID, TASKS_ID, TODAY_ID, subjectOf } from './model'
import { tileLabel, tileView } from './tileView'
import { pluralize } from '../../patterns/pluralize'

export const DAY_LINE_FACTS = 3
export const MEETING_SOON_MS = 3 * 60 * 60 * 1000
const MINUTE = 60 * 1000

export interface DayLineInput {
  needs?: number
  meetings?: DayItem[]
  pins?: HomePin[]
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
    if (item.kind !== 'meeting' || item.allDay) return []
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

const FIGURE = /(\d[\d,]*(?:\.\d+)?)\s?(%|pt)/

export interface NumberMove {
  pin: HomePin
  tone: 'good' | 'bad'
  said: string
}

export function biggestMove(pins: HomePin[]): NumberMove | null {
  const moves = pins.flatMap((pin) => {
    if (!pin.available || !pin.last_value) return []
    const { state } = tileView(pin.last_value)
    if (state.kind !== 'ready' || !state.change) return []
    const { movement, tone, text } = state.change
    if (movement === 'flat' || tone === 'neutral') return []
    const match = FIGURE.exec(state.change.short ?? text)
    const size = state.change.size
    if (!match && !size) return []
    const amount = match ? Number.parseFloat(match[1]!.replace(/,/g, '')) : size!.amount
    const figure = match
      ? `${match[1]}${match[2] === 'pt' ? ' pt' : '%'}`
      : (state.change.short?.replace(/^[+−-]/, '') ??
        `${formatNumber(size!.amount, { digits: size!.unit === 'pt' ? 1 : 0 })}${size!.unit === 'pt' ? ' pt' : '%'}`)
    const subject = subjectOf(tileLabel(pin.query_name, pin.query_description))
    const said = /target/i.test(text)
      ? `${subject} ${figure} ${movement === 'up' ? 'over' : 'under'} target`
      : `${subject} ${movement} ${figure}`
    return [{ pin, tone, amount, said }]
  })
  const worst = moves.filter((m) => m.tone === 'bad').sort((a, b) => b.amount - a.amount)[0]
  const best = moves.filter((m) => m.tone === 'good').sort((a, b) => b.amount - a.amount)[0]
  const pick = worst ?? best
  return pick
    ? { pin: pick.pin, tone: pick.tone === 'bad' ? 'bad' : 'good', said: pick.said }
    : null
}

export function numberFact(pins: HomePin[]): LineFact | null {
  const pick = biggestMove(pins)
  return pick ? { id: `number:${pick.pin.id}`, text: pick.said, href: `#${NUMBERS_ID}` } : null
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
    text: pluralize(overdue, 'overdue task'),
    href: `#${TASKS_ID}`,
  }
}

export function dayLine({
  needs,
  meetings,
  pins,
  tasks,
  now = new Date(),
}: DayLineInput): LineFact[] {
  const facts: (LineFact | null)[] = [
    needs && needs > 0
      ? {
          id: 'needs',
          text: pluralize(needs, 'thing needs you', 'things need you'),
          href: `#${NEEDS_ID}`,
        }
      : null,
    meetings ? meetingFact(meetings, now) : null,
    pins ? numberFact(pins) : null,
    tasks ? overdueFact(tasks, now) : null,
  ]
  return facts.filter((fact): fact is LineFact => fact !== null).slice(0, DAY_LINE_FACTS)
}
