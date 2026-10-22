import { describe, expect, it } from 'vitest'
import { formatExact } from '../../patterns'
import { dateText } from './columns'

describe('dateText', () => {
  const now = new Date('2026-10-21T15:00:00')

  it('says how long ago for recent edits', () => {
    expect(dateText('2026-10-19T15:00:00', now).label).toBe('2 days ago')
  })

  it('keeps one relative format for older edits, with the exact time on hover', () => {
    expect(dateText('2026-10-12T14:50:00', now).label).toBe('last week')
    expect(dateText('2026-08-21T15:00:00', now).label).toBe('2 months ago')
    expect(dateText('2026-10-12T14:50:00', now).title).toBe(formatExact('2026-10-12T14:50:00'))
  })
})
