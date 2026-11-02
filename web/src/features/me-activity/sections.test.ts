import { describe, expect, it } from 'vitest'
import { overviewMeta } from './sections'

describe('overviewMeta', () => {
  it('says an active day is a calendar day and that every panel is in UTC', () => {
    const settled = overviewMeta('4 Oct – 2 Nov 2026', null)
    expect(settled).toContain('An active day is a calendar day with at least one session.')
    expect(settled).toContain('Dates are in UTC and apply to every panel on this page.')
    expect(settled).toContain('4 Oct – 2 Nov 2026')
  })

  it('keeps the method while the period is updating', () => {
    expect(overviewMeta('4 Oct – 2 Nov 2026', 90)).toMatch(
      /^Updating to the last 90 days — still showing 4 Oct – 2 Nov 2026\. An active day is a calendar day/,
    )
  })
})
