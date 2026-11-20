import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { formatExact } from '../../patterns/timeFormat'
import {
  dayOfEnd,
  endPresets,
  endChange,
  endFromDay,
  END_REMINDER_HOURS,
  endedText,
  endsSoon,
  extendsEnd,
  hasEnded,
  isLocalMidnight,
  lastDayBefore,
} from './accessEnds'

let saved: string | undefined
beforeEach(() => {
  saved = process.env.TZ
})
afterEach(() => {
  process.env.TZ = saved
})

describe('access end from a day', () => {
  it('is the next local midnight with the zone offset', () => {
    process.env.TZ = 'Europe/Prague'
    expect(endFromDay(new Date(2026, 11, 31))).toBe('2027-01-01T00:00:00+01:00')
    process.env.TZ = 'America/New_York'
    expect(endFromDay(new Date(2026, 6, 14))).toBe('2026-07-15T00:00:00-04:00')
  })

  it('crosses a spring-forward boundary on the right side', () => {
    process.env.TZ = 'Europe/Prague'
    const end = endFromDay(new Date(2026, 2, 28))
    expect(end).toBe('2026-03-29T00:00:00+01:00')
    expect(endFromDay(new Date(2026, 2, 29))).toBe('2026-03-30T00:00:00+02:00')
    expect(Date.parse(endFromDay(new Date(2026, 2, 29))) - Date.parse(end)).toBe(23 * 3600_000)
  })

  it('crosses a fall-back boundary on the right side', () => {
    process.env.TZ = 'Europe/Prague'
    const end = endFromDay(new Date(2026, 9, 24))
    expect(end).toBe('2026-10-25T00:00:00+02:00')
    expect(Date.parse(endFromDay(new Date(2026, 9, 25))) - Date.parse(end)).toBe(25 * 3600_000)
  })

  it('reads the through-day back from the instant', () => {
    process.env.TZ = 'Europe/Prague'
    const end = endFromDay(new Date(2026, 11, 31))
    expect(isLocalMidnight(end)).toBe(true)
    expect(dayOfEnd(end)).toEqual(new Date(2026, 11, 31))
    expect(dayOfEnd('2026-12-31T10:00:00+01:00')).toEqual(new Date(2026, 11, 31))
    expect(isLocalMidnight('2026-12-31T10:00:00+01:00')).toBe(false)
  })
})

describe('what a save sends for an end', () => {
  it('omits an unchanged end, even in another notation of the same instant', () => {
    expect(endChange('2027-01-01T00:00:00+01:00', '2026-12-31T23:00:00Z')).toBeUndefined()
    expect(endChange(null, undefined)).toBeUndefined()
  })

  it('sends a changed end and null for a cleared one', () => {
    expect(endChange(null, '2027-01-01T00:00:00+01:00')).toBe('2027-01-01T00:00:00+01:00')
    expect(endChange('2027-01-01T00:00:00+01:00', '2027-02-01T00:00:00+01:00')).toBe(
      '2027-02-01T00:00:00+01:00',
    )
    expect(endChange('2027-01-01T00:00:00+01:00', null)).toBeNull()
  })
})

describe('how an ended access reads', () => {
  it('names the time to the minute and the zone, also for an end at midnight', () => {
    const midnight = endFromDay(new Date(2020, 0, 14))
    const text = endedText(midnight)
    expect(text).toBe(`Ended on ${formatExact(new Date(Date.parse(midnight) - 60_000))}`)
    expect(text).toMatch(/\d:\d{2}/)
    expect(endedText('2020-01-14T10:30:00Z')).toBe(
      `Ended on ${formatExact('2020-01-14T10:30:00Z')}`,
    )
  })
})

describe('a foreign group end', () => {
  it('counts a later or removed end as extending and an earlier one as not', () => {
    const held = '2099-06-01T00:00:00+02:00'
    expect(extendsEnd(held, '2099-07-01T00:00:00+02:00')).toBe(true)
    expect(extendsEnd(held, null)).toBe(true)
    expect(extendsEnd(held, '2099-05-01T00:00:00+02:00')).toBe(false)
    expect(extendsEnd(held, held)).toBe(false)
    expect(extendsEnd(null, '2099-07-01T00:00:00+02:00')).toBe(false)
  })

  it('offers only days whose end is not after the stored one', () => {
    process.env.TZ = 'Europe/Prague'
    const midnight = endFromDay(new Date(2099, 5, 1))
    expect(lastDayBefore(midnight)).toEqual(new Date(2099, 5, 1))
    expect(Date.parse(endFromDay(lastDayBefore(midnight)!))).toBe(Date.parse(midnight))
    const afternoon = '2099-06-01T15:00:00+02:00'
    expect(lastDayBefore(afternoon)).toEqual(new Date(2099, 4, 31))
    expect(Date.parse(endFromDay(lastDayBefore(afternoon)!))).toBeLessThan(Date.parse(afternoon))
  })
})

describe('access end reminder window', () => {
  const now = Date.parse('2026-11-13T12:00:00Z')
  const hours = (n: number) => new Date(now + n * 3_600_000).toISOString()

  it('matches the server default of three days', () => {
    expect(END_REMINDER_HOURS).toBe(72)
  })

  it('is soon only inside the window before the end', () => {
    expect(endsSoon(hours(1), now)).toBe(true)
    expect(endsSoon(hours(72), now)).toBe(true)
    expect(endsSoon(hours(73), now)).toBe(false)
    expect(endsSoon(hours(-1), now)).toBe(false)
    expect(endsSoon(null, now)).toBe(false)
    expect(endsSoon('not a date', now)).toBe(false)
  })

  it('has ended once the instant passes', () => {
    expect(hasEnded(hours(0), now)).toBe(true)
    expect(hasEnded(hours(-5), now)).toBe(true)
    expect(hasEnded(hours(5), now)).toBe(false)
    expect(hasEnded(undefined, now)).toBe(false)
  })
})

describe('endPresets', () => {
  const days = (today: Date, last: Date | null = null) =>
    endPresets(today, last).map((preset) => preset.day.getDate())

  it('skips Friday when it is tomorrow or a week out, and drops days past the limit', () => {
    expect(days(new Date(2026, 10, 20))).toEqual([21, 27, 20])
    expect(days(new Date(2026, 10, 19))).toEqual([20, 26, 19])
    expect(days(new Date(2026, 10, 16), new Date(2026, 10, 23))).toEqual([17, 20, 23])
  })
})
