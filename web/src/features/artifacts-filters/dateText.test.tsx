import { describe, expect, it } from 'vitest'
import { dateText } from './columns'

describe('dateText', () => {
  const now = new Date('2026-10-21T15:00:00')

  it('says how long ago for recent edits', () => {
    expect(dateText('2026-10-19T15:00:00', now).label).toBe('2 days ago')
  })
})
