import { describe, expect, it } from 'vitest'
import { nextRunState } from './nextRunState'

const NOW = new Date('2026-10-12T12:00:00Z')
const minutes = (n: number) => new Date(NOW.getTime() + n * 60_000).toISOString()

describe('nextRunState', () => {
  it('is late once the due time is more than five minutes past', () => {
    expect(nextRunState(minutes(-6), NOW)).toBe('late')
    expect(nextRunState(minutes(-24 * 60), NOW)).toBe('late')
  })

  it('is due within five minutes of the due time', () => {
    expect(nextRunState(minutes(0), NOW)).toBe('due')
    expect(nextRunState(minutes(-5), NOW)).toBe('due')
  })

  it('is upcoming before the due time', () => {
    expect(nextRunState(minutes(1), NOW)).toBe('upcoming')
  })
})
