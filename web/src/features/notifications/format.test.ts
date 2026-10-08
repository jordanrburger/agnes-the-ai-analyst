import { describe, expect, it } from 'vitest'
import { activityAt, dayGroup, shortTime } from './format'

const wednesday = new Date(2026, 9, 7, 15, 0)

describe('dayGroup', () => {
  it('groups by calendar day and week, with weeks starting on Monday', () => {
    expect(dayGroup(new Date(2026, 9, 7, 8).toISOString(), wednesday)).toBe('Today')
    expect(dayGroup(new Date(2026, 9, 6, 23).toISOString(), wednesday)).toBe('Yesterday')
    expect(dayGroup(new Date(2026, 9, 5, 9).toISOString(), wednesday)).toBe('This week')
    expect(dayGroup(new Date(2026, 9, 4, 22).toISOString(), wednesday)).toBe('Last week')
    expect(dayGroup(new Date(2026, 8, 28, 9).toISOString(), wednesday)).toBe('Last week')
    expect(dayGroup(new Date(2026, 8, 27, 9).toISOString(), wednesday)).toBe('Earlier')
  })

  it('puts a handled item at the time it was handled', () => {
    expect(activityAt({ created_at: 'a', resolved_at: 'b' })).toBe('b')
    expect(activityAt({ created_at: 'a', resolved_at: null })).toBe('a')
  })
})

describe('shortTime', () => {
  it('says how long ago in the fewest characters, like a mail list', () => {
    expect(shortTime(new Date(2026, 9, 7, 14, 59, 40).toISOString(), wednesday)).toBe('now')
    expect(shortTime(new Date(2026, 9, 7, 14, 48).toISOString(), wednesday)).toBe('12m')
    expect(shortTime(new Date(2026, 9, 7, 10, 0).toISOString(), wednesday)).toBe('5h')
    expect(shortTime(new Date(2026, 9, 5, 15, 0).toISOString(), wednesday)).toBe('2d')
    expect(shortTime(new Date(2026, 8, 20, 9).toISOString(), wednesday)).toBe('Sep 20')
    expect(shortTime(new Date(2025, 8, 20, 9).toISOString(), wednesday)).toBe('Sep 2025')
  })
})
