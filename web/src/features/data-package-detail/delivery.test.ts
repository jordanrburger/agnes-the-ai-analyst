import { describe, expect, it } from 'vitest'
import { deliveryLines } from './delivery'
import type { OverviewDelivery, OverviewShare } from './types'

function share(overrides: Partial<OverviewShare> = {}): OverviewShare {
  return {
    grant_id: 'g1',
    group_id: 'grp1',
    group_name: 'Finance',
    requirement: 'required',
    member_count: 3,
    is_everyone: false,
    ...overrides,
  }
}

function delivery(overrides: Partial<OverviewDelivery> = {}): OverviewDelivery {
  return {
    auto_people: 0,
    pulled: 0,
    stale: 0,
    optional_only: 0,
    cutoff_days: 14,
    withheld: null,
    withheld_status: null,
    nothing_to_deliver: false,
    ...overrides,
  }
}

describe('deliveryLines', () => {
  it('reports nothing delivered when there is no sharing at all', () => {
    expect(deliveryLines([], delivery())).toEqual([
      { kind: 'none', text: 'Nothing is delivered — share it with a group first.' },
    ])
  })

  it('reports nothing-to-deliver when no table in the package has ever synced', () => {
    const lines = deliveryLines([share()], delivery({ nothing_to_deliver: true }))
    expect(lines).toEqual([
      {
        kind: 'stale',
        text: 'Nothing to deliver yet — no table in this package has ever synced. Grants are in place; the data is not.',
      },
      { kind: 'none', text: 'Check the sync →', href: '/admin/sync' },
    ])
  })

  it('reports a draft package as reaching nobody, with no would-line when nobody is granted', () => {
    const lines = deliveryLines([share()], delivery({ withheld: 'hidden' }))
    expect(lines).toEqual([
      {
        kind: 'stale',
        text: 'Status is draft — this reaches nobody. It is hidden from every analyst Library and no table in it is delivered.',
      },
    ])
  })

  it('reports an undeliverable (coming-soon) package, with the would-line when grants exist', () => {
    const lines = deliveryLines(
      [share()],
      delivery({ withheld: 'undeliverable', auto_people: 2, optional_only: 1 }),
    )
    expect(lines).toEqual([
      {
        kind: 'stale',
        text: 'Status is coming soon — visible in the Library, but not delivered. No local copy is downloaded.',
      },
      {
        kind: 'none',
        text: '3 people are already granted it, and will receive it as soon as the status changes.',
      },
    ])
  })

  it('reports the singular would-line for exactly one person', () => {
    const lines = deliveryLines([share()], delivery({ withheld: 'hidden', auto_people: 1 }))
    expect(lines[1]).toEqual({
      kind: 'none',
      text: '1 person is already granted it, and will receive it as soon as the status changes.',
    })
  })

  it('reports the full automatic/pulled/stale breakdown, plus the optional-only and mixed lines', () => {
    const lines = deliveryLines(
      [share({ requirement: 'required' }), share({ requirement: 'available', group_id: 'grp2' })],
      delivery({ auto_people: 5, pulled: 3, stale: 2, optional_only: 4, cutoff_days: 14 }),
    )
    expect(lines).toEqual([
      { kind: 'auto', text: '5 people get this automatically.' },
      { kind: 'ok', text: '3 have it on their machine (pulled in the last 14 days).' },
      { kind: 'stale', text: '2 have not pulled since — shared, not yet delivered.' },
      { kind: 'none', text: '4 more can add it themselves from their Library.' },
      { kind: 'none', text: '1 of 2 groups have it automatically.' },
    ])
  })

  it('uses singular wording for exactly one person in each bucket', () => {
    const lines = deliveryLines([share()], delivery({ auto_people: 1, pulled: 1, stale: 1 }))
    expect(lines[0]?.text).toBe('1 person gets this automatically.')
    expect(lines[1]?.text).toBe('1 has it on their machine (pulled in the last 14 days).')
    expect(lines[2]?.text).toBe('1 has not pulled since — shared, not yet delivered.')
  })

  it('reports nobody-automatic when every grant is optional', () => {
    const lines = deliveryLines(
      [share({ requirement: 'available' })],
      delivery({ optional_only: 1 }),
    )
    expect(lines).toEqual([
      { kind: 'none', text: 'Nobody gets this automatically — every grant here is optional.' },
      { kind: 'none', text: '1 more can add it themselves from their Library.' },
    ])
  })

  it('omits the mixed-groups line when every group shares the same tier', () => {
    const lines = deliveryLines(
      [share({ requirement: 'required' }), share({ requirement: 'required', group_id: 'grp2' })],
      delivery({ auto_people: 5, pulled: 5 }),
    )
    expect(lines.map((l) => l.kind)).toEqual(['auto', 'ok'])
  })
})
