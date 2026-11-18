import { describe, expect, it } from 'vitest'
import { GAP_INTRO, gapDone } from './gapResolver'

describe('gap resolver copy', () => {
  it('says plainly that nothing has been shared yet', () => {
    expect(GAP_INTRO).toContain('nothing has been shared with you yet')
    expect(GAP_INTRO).not.toMatch(/stack/i)
  })

  it('confirms the added packages without the retired Stack word', () => {
    expect(gapDone(2)).toContain('added 2 packages for you')
    expect(gapDone(2)).not.toMatch(/stack/i)
  })
})
