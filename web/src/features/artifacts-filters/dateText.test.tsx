import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { formatExact } from '../../patterns'
import { dateText } from './columns'

describe('dateText', () => {
  const now = new Date('2026-10-21T15:00:00')
  beforeEach(() => {
    document.documentElement.dataset.look = 'next'
  })
  afterEach(() => {
    delete document.documentElement.dataset.look
  })

  it('says how long ago for recent edits', () => {
    expect(dateText('2026-10-19T15:00:00', now, true).label).toBe('2 days ago')
  })

  it('keeps one relative format for older edits, with the exact time on hover', () => {
    expect(dateText('2026-10-12T14:50:00', now, true).label).toBe('last week')
    expect(dateText('2026-08-21T15:00:00', now, true).label).toBe('2 months ago')
    expect(dateText('2026-10-12T14:50:00', now, true).title).toBe(
      formatExact('2026-10-12T14:50:00'),
    )
  })

  it('stays on the classic dates without the new look', () => {
    delete document.documentElement.dataset.look
    expect(dateText('2026-10-19T15:00:00', now).label).toBe('2 days ago')
    expect(dateText('2026-08-21T15:00:00', now, true).label).toBe('61 days ago')
  })
})
