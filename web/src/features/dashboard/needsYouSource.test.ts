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
  it.each([
    {
      id: 'uses the server total so Home, the rail poll and the first paint agree',
      counts: {
        needs_you: 4,
        needs_you_new: 0,
        updates_unread: 0,
        agents_need_you: 2,
        admin_signals: 1,
      },
      lists: group(5, 9, 3),
      expected: 6,
    },
    {
      id: 'falls back to the loaded lists before the count arrives',
      counts: undefined,
      lists: group(1, 2, 3),
      expected: 3,
    },
    {
      id: 'falls back per part when an older server leaves a part out',
      counts: { needs_you: 4, needs_you_new: 0, updates_unread: 0 },
      lists: group(1, 2, 3),
      expected: 5,
    },
  ])('$id', ({ lists, counts, expected }) => {
    expect(needsYouTotal(lists, counts)).toBe(expected)
  })

  it('never counts admin checks, which are shared workspace upkeep', () => {
    const counts = { needs_you: 0, needs_you_new: 0, updates_unread: 0, admin_signals: 12 }
    expect(needsYouTotal(group(0, 0, 12), counts)).toBe(0)
    expect(needsYouTotal(group(0, 0, 12), undefined)).toBe(0)
  })
})
