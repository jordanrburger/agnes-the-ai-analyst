import { describe, expect, it } from 'vitest'
import { ACTIVE_DAY_METHOD, overviewMeta } from './sections'

describe('overviewMeta', () => {
  it('explains how days are counted in both the settled and the updating state', () => {
    const range = '4 Oct – 2 Nov 2026'
    for (const meta of [overviewMeta(range, null), overviewMeta(range, 90)]) {
      expect(meta).toContain(range)
      expect(meta.endsWith(ACTIVE_DAY_METHOD)).toBe(true)
    }
  })
})
