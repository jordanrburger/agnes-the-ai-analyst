import { describe, expect, it } from 'vitest'
import { changedWhen } from './documentChange'

const NOW = new Date(2026, 10, 27, 10, 0)

describe('when a document changed', () => {
  it('says today or yesterday, and a plain date for anything older', () => {
    expect(changedWhen(new Date(2026, 10, 27, 8, 0).toISOString(), NOW)).toBe('today')
    expect(changedWhen(new Date(2026, 10, 26, 23, 0).toISOString(), NOW)).toBe('yesterday')
    const older = changedWhen('2026-10-06T14:32:00+00:00', NOW)
    expect(older).toMatch(/2026/)
    expect(older).not.toMatch(/ago|:/)
    expect(changedWhen('not a date', NOW)).toBe('')
  })
})
