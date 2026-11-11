import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { dayOfEnd, endChange, endFromDay, isLocalMidnight } from './accessEnds'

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
