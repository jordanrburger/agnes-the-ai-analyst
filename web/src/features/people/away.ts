import { calendarDay, dayDate, dayRange } from '../../patterns/moment'
import type { Away } from './model'

export function awayUntil(
  away: Away | null | undefined,
  now: Date = new Date(),
): string | undefined {
  if (!away?.today) return undefined
  const end = calendarDay(away.end_date)
  if (!end) return undefined
  return away.end_half_day ? `${dayDate(end, now)}, midday` : dayDate(end, now)
}

export function awayLine(
  away: Away | null | undefined,
  now: Date = new Date(),
): string | undefined {
  if (!away) return undefined
  if (away.today) {
    const until = awayUntil(away, now)
    return until ? `Away until ${until}` : undefined
  }
  const start = calendarDay(away.start_date)
  const end = calendarDay(away.end_date)
  return start && end ? `Away ${dayRange(start, end, now)}` : undefined
}
