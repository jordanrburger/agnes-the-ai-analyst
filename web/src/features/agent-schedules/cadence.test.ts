import { describe, expect, it } from 'vitest'
import { clock } from '../../patterns'
import { cadenceWords } from './cadence'

describe('cadenceWords', () => {
  it('never shows a cron line: a schedule the server could not word is a custom one', () => {
    expect(cadenceWords('0 6 1 * *', '0 6 1 * *')).toBe('Custom schedule')
    expect(cadenceWords('cron 0 6 1 * *', 'cron 0 6 1 * *')).toBe('Custom schedule')
    expect(cadenceWords(null, 'cron 0 6 1 * *')).toBe('Custom schedule')
  })

  it('keeps words without a time as they are', () => {
    expect(cadenceWords('Every hour', 'every 1h')).toBe('Every hour')
  })

  it("gives the times in the reader's own clock, and keeps UTC only for a reader on UTC", () => {
    const at = new Date('2026-10-12T06:00:00Z')
    const local = clock(at)
    const shift = Math.round(
      (Date.UTC(at.getFullYear(), at.getMonth(), at.getDate()) -
        Date.UTC(at.getUTCFullYear(), at.getUTCMonth(), at.getUTCDate())) /
        86_400_000,
    )
    const day = shift === 1 ? ' next day' : shift === -1 ? ' previous day' : ''
    const expected =
      at.getTimezoneOffset() === 0 ? 'Weekdays at 06:00 UTC' : `Weekdays at ${local}${day}`
    expect(cadenceWords('Weekdays at 06:00 UTC', 'cron 0 6 * * 1-5', at.toISOString())).toBe(
      expected,
    )
  })
})
