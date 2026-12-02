import { describe, expect, it } from 'vitest'
import {
  calendarDay,
  clock,
  groupByPeriod,
  momentText,
  periodLabel,
  recencyLabel,
  relativeAgo,
  shortDate,
  sinceWord,
  weekday,
} from './moment'

const NOW = new Date(2026, 9, 15, 14, 0)
const at = (days: number, h = 8, m = 2) => new Date(2026, 9, 15 + days, h, m)

describe('momentText', () => {
  it('shows the clock alone for today and yesterday', () => {
    expect(momentText(at(0), NOW)).toBe(clock(at(0)))
    expect(momentText(at(-1), NOW)).toBe(clock(at(-1)))
  })

  it('adds the weekday for yesterday when the day is asked for, and for this and last week', () => {
    expect(momentText(at(-1), NOW, { withDay: true })).toBe(`${weekday(at(-1))} ${clock(at(-1))}`)
    expect(momentText(at(-5), NOW)).toBe(`${weekday(at(-5))} ${clock(at(-5))}`)
  })

  it('shows the date for anything older and adds the year outside this one', () => {
    expect(momentText(at(-40), NOW)).toBe(shortDate(at(-40), NOW))
    expect(momentText(new Date(2025, 2, 3, 9), NOW)).toContain('2025')
  })

  it('is empty for a missing or broken moment', () => {
    expect(momentText(null, NOW)).toBe('')
    expect(momentText('nope', NOW)).toBe('')
  })
})

describe('periodLabel', () => {
  it('names the day, week and month a moment falls in', () => {
    expect(periodLabel(at(0), NOW)).toBe('Today')
    expect(periodLabel(at(-1), NOW)).toBe('Yesterday')
    expect(periodLabel(at(-3), NOW)).toBe('This week')
    expect(periodLabel(at(-9), NOW)).toBe('Last week')
    expect(periodLabel(at(-60), NOW)).toBe(at(-60).toLocaleDateString(undefined, { month: 'long' }))
    expect(periodLabel(new Date(2025, 4, 3), NOW)).toContain('2025')
    expect(periodLabel(null, NOW)).toBe('Earlier')
  })

  it('groups a sorted list into consecutive periods', () => {
    const groups = groupByPeriod([at(0), at(0, 7), at(-1), at(-60)], (d) => d, NOW)
    expect(groups.map((g) => [g.label, g.items.length])).toEqual([
      ['Today', 2],
      ['Yesterday', 1],
      [periodLabel(at(-60), NOW), 1],
    ])
  })
})

describe('recencyLabel', () => {
  it('names today, yesterday, the rest of this week and month, then the month', () => {
    expect(recencyLabel(at(0), NOW)).toBe('Today')
    expect(recencyLabel(at(-1), NOW)).toBe('Yesterday')
    expect(recencyLabel(at(-3), NOW)).toBe('Earlier this week')
    expect(recencyLabel(at(-9), NOW)).toBe('Earlier this month')
    expect(recencyLabel(at(-20), NOW)).toBe(
      at(-20).toLocaleDateString(undefined, { month: 'long' }),
    )
    expect(recencyLabel(new Date(2025, 9, 3), NOW)).toContain('2025')
  })
})

describe('relativeAgo and sinceWord', () => {
  it('counts back from now and falls to a date after a week', () => {
    expect(relativeAgo(new Date(NOW.getTime() - 30_000), NOW)).toBe('just now')
    expect(relativeAgo(new Date(NOW.getTime() - 5 * 60_000), NOW)).toBe('5 min ago')
    expect(relativeAgo(new Date(NOW.getTime() - 3 * 3_600_000), NOW)).toBe('3 h ago')
    expect(relativeAgo(at(-1), NOW)).toBe('yesterday')
    expect(relativeAgo(at(-3), NOW)).toBe('3 days ago')
    expect(relativeAgo(at(-20), NOW)).toBe(shortDate(at(-20), NOW))
  })

  it('says since when in the nearest word', () => {
    expect(sinceWord(at(0), NOW)).toBe('today')
    expect(sinceWord(at(-1), NOW)).toBe('yesterday')
    expect(sinceWord(at(-3), NOW)).toBe(weekday(at(-3)))
    expect(sinceWord(null, NOW)).toBe('earlier')
  })
})

describe('calendarDay', () => {
  it('reads an ISO day as that day in the viewer’s zone, not as midnight UTC', () => {
    expect(calendarDay('2026-11-28')).toEqual(new Date(2026, 10, 28))
    expect(calendarDay('28/11/2026')).toBeNull()
  })
})
