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
      expected: 7,
    },
    {
      id: 'falls back to the loaded lists before the count arrives',
      counts: undefined,
      lists: group(1, 2, 3),
      expected: 6,
    },
    {
      id: 'falls back per part when an older server leaves a part out',
      counts: { needs_you: 4, needs_you_new: 0, updates_unread: 0 },
      lists: group(1, 2, 3),
      expected: 8,
    },
  ])('$id', ({ lists, counts, expected }) => {
    expect(needsYouTotal(lists, counts)).toBe(expected)
  })
})
