import { describe, expect, it } from 'vitest'
import { clock, dateTime, relativeAgo, shortDate } from '../../patterns'
import { elapsed, nextRunWords, sinceDate, whenShort } from './when'

const NOW = new Date(2026, 9, 11, 14, 0)
const at = (days: number, h: number, m = 0) => new Date(2026, 9, 11 + days, h, m)

describe('whenShort', () => {
  it('says the day and time of a run ahead', () => {
    expect(whenShort(at(0, 17).toISOString(), NOW)).toBe(`Today ${clock(at(0, 17))}`)
    expect(whenShort(at(1, 9).toISOString(), NOW)).toBe(`Tomorrow ${clock(at(1, 9))}`)
    const fri = at(5, 9)
    expect(whenShort(fri.toISOString(), NOW)).toBe(
      `${fri.toLocaleDateString(undefined, { weekday: 'short' })} ${clock(fri)}`,
    )
    expect(whenShort(at(20, 9).toISOString(), NOW)).toBe(shortDate(at(20, 9), NOW))
  })

  it('is due for five minutes, then late with the time it was due', () => {
    expect(whenShort(at(0, 13, 57).toISOString(), NOW)).toBe('Due now')
    expect(whenShort(at(0, 13, 55).toISOString(), NOW)).toBe('Due now')
    expect(whenShort(at(0, 13, 50).toISOString(), NOW)).toBe(`Late · ${clock(at(0, 13, 50))}`)
    const sat = at(-2, 9)
    expect(whenShort(sat.toISOString(), NOW)).toBe(
      `Late · ${sat.toLocaleDateString(undefined, { weekday: 'short' })} ${clock(sat)}`,
    )
  })

  it('waits for a run in progress instead of reading as late', () => {
    expect(whenShort(at(0, 13).toISOString(), NOW, true)).toBe('After this run')
    expect(whenShort(at(1, 9).toISOString(), NOW, true)).toBe(`Tomorrow ${clock(at(1, 9))}`)
  })

  it('is empty for no time or a broken one', () => {
    expect(whenShort(null, NOW)).toBe('')
    expect(whenShort('soon', NOW)).toBe('')
  })
})

describe('time formats', () => {
  it('keeps AM/PM on the same line as the time', () => {
    expect(clock(at(0, 9), 'en-US')).toBe('9:00\u00a0AM')
    expect(clock(at(0, 21), 'en-US')).toBe('9:00\u00a0PM')
  })

  it('drops the year in the current year only', () => {
    expect(shortDate(new Date(2026, 9, 7), NOW)).not.toContain('2026')
    expect(shortDate(new Date(2025, 9, 7), NOW)).toContain('2025')
    expect(dateTime(at(0, 9).toISOString(), NOW)).not.toContain('2026')
    expect(sinceDate(new Date(2026, 9, 7).toISOString(), NOW)).toBe(
      `since ${shortDate(new Date(2026, 9, 7), NOW)}`,
    )
    expect(sinceDate(null, NOW)).toBeNull()
  })
})

describe('durations', () => {
  it('keeps a number and its unit together', () => {
    expect(elapsed(new Date(NOW.getTime() - 5 * 60_000).toISOString(), NOW)).toBe('5\u00a0min')
    expect(elapsed(new Date(NOW.getTime() - 7 * 3_600_000).toISOString(), NOW)).toBe('7\u00a0h')
    expect(relativeAgo(new Date(NOW.getTime() - 24 * 60_000).toISOString(), NOW)).toBe(
      '24\u00a0min ago',
    )
    expect(relativeAgo(new Date(NOW.getTime() - 18 * 3_600_000).toISOString(), NOW)).toBe(
      '18\u00a0h ago',
    )
    expect(relativeAgo(new Date(NOW.getTime() - 3 * 86_400_000).toISOString(), NOW)).toBe(
      '3\u00a0days ago',
    )
  })

  it('names an older run by its date, with no year in the current year', () => {
    expect(relativeAgo(at(-10, 9).toISOString(), NOW)).toBe(shortDate(at(-10, 9), NOW))
    expect(relativeAgo(at(-10, 9).toISOString(), NOW)).not.toMatch(/2026/)
  })
})

describe('nextRunWords', () => {
  it('says Next run with the day in lower case after it', () => {
    expect(nextRunWords(at(1, 8).toISOString(), NOW)).toBe(`Next run tomorrow ${clock(at(1, 8))}`)
    expect(nextRunWords(at(0, 17).toISOString(), NOW)).toBe(`Next run today ${clock(at(0, 17))}`)
  })

  it('says a missed run is late instead of calling it the next one', () => {
    expect(nextRunWords(at(0, 13, 50).toISOString(), NOW)).toBe(
      `Late, it was due ${clock(at(0, 13, 50))}`,
    )
  })
})
