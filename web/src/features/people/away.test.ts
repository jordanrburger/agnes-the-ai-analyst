import { describe, expect, it } from 'vitest'
import { dayDate, dayRange } from '../../patterns/moment'
import { awayLine, awayUntil } from './away'
import { whyColumn } from './peopleWhy'
import type { Away, PeopleSearchRow } from './model'

const NOW = new Date(2026, 10, 21, 10)

const away = (start: string, end: string, extra: Partial<Away> = {}): Away => ({
  start_date: start,
  end_date: end,
  start_half_day: false,
  end_half_day: false,
  today: true,
  ...extra,
})

describe('the Away line on a person', () => {
  it('names the last day away, and midday when it ends at midday', () => {
    expect(awayLine(away('2026-11-19', '2026-11-28'), NOW)).toBe(
      `Away until ${dayDate(new Date(2026, 10, 28), NOW)}`,
    )
    expect(awayLine(away('2026-11-19', '2026-11-28', { end_half_day: true }), NOW)).toBe(
      `Away until ${dayDate(new Date(2026, 10, 28), NOW)}, midday`,
    )
  })

  it('shows an absence still to come as its days, and the List says until when only for today', () => {
    const soon = away('2026-12-01', '2026-12-05', { today: false })
    expect(awayLine(soon, NOW)).toBe(
      `Away ${dayRange(new Date(2026, 11, 1), new Date(2026, 11, 5), NOW)}`,
    )
    expect(awayUntil(soon, NOW)).toBeUndefined()
    const column = whyColumn('away', { membership: new Map(), reasons: new Map() })
    expect(column?.header).toBe('Away until')
    expect(column?.cell({ away: away('2026-11-19', '2026-11-27') } as PeopleSearchRow)).toBe(
      awayUntil(away('2026-11-19', '2026-11-27')),
    )
  })
})
