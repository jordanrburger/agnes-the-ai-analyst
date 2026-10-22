import { describe, expect, it } from 'vitest'
import { AGNES_SOURCE } from './dayModel'
import { needsYouTotal, type NeedsYouList } from './needsYouSource'

const group = (agent: number, inbox: number, signal: number): NeedsYouList => ({
  kind: 'agent',
  source: AGNES_SOURCE,
  state: 'ready',
  items: [],
  counts: { agent, inbox, signal },
})

describe('needsYouTotal', () => {
  it('uses the server total so Home, the rail poll and the first paint agree', () => {
    const counts = {
      needs_you: 4,
      needs_you_new: 0,
      updates_unread: 0,
      agents_need_you: 2,
      admin_signals: 1,
    }
    expect(needsYouTotal(group(5, 9, 3), counts)).toBe(7)
  })

  it('falls back to the loaded lists before the count arrives', () => {
    expect(needsYouTotal(group(1, 2, 3), undefined)).toBe(6)
  })

  it('falls back per part when an older server leaves a part out', () => {
    expect(
      needsYouTotal(group(1, 2, 3), { needs_you: 4, needs_you_new: 0, updates_unread: 0 }),
    ).toBe(8)
  })
})
