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

  it.each([
    ['2026-10-19T15:00:00', '2 days ago'],
    ['2026-10-12T14:50:00', 'last week'],
    ['2026-08-21T15:00:00', '2 months ago'],
  ])('keeps one relative format for an edit at %s, with the exact time on hover', (at, label) => {
    expect(dateText(at, now, true).label).toBe(label)
    expect(dateText(at, now, true).title).toBe(formatExact(at))
  })

  it('stays on the classic dates without the new look', () => {
    delete document.documentElement.dataset.look
    expect(dateText('2026-10-19T15:00:00', now).label).toBe('2 days ago')
    expect(dateText('2026-08-21T15:00:00', now, true).label).toBe('61 days ago')
  })
})
