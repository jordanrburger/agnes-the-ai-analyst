import { describe, expect, it } from 'vitest'
import { weekRhythm } from './weekRhythm'

describe('weekRhythm', () => {
  it('reads a weekday schedule with Monday first', () => {
    const rhythm = weekRhythm('0 8 * * 1-5')
    expect(rhythm?.time).toBe('8:00')
    expect([...(rhythm?.days ?? [])].sort()).toEqual([0, 1, 2, 3, 4])
  })

  it('treats 0 and 7 as Sunday', () => {
    expect([...(weekRhythm('30 7 * * 0,7')?.days ?? [])]).toEqual([6])
  })

  it('reads Agnes daily and cron-prefixed schedules', () => {
    expect(weekRhythm('daily 09:00')).toEqual({
      days: new Set([0, 1, 2, 3, 4, 5, 6]),
      time: '9:00',
    })
    expect(weekRhythm('cron 15 6 * * 1')?.time).toBe('6:15')
  })

  it('gives up on schedules a week strip cannot draw', () => {
    expect(weekRhythm('*/15 * * * *')).toBeNull()
    expect(weekRhythm('0 9 1 * *')).toBeNull()
    expect(weekRhythm('every 30m')).toBeNull()
  })
})
