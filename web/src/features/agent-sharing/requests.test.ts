import { describe, expect, it } from 'vitest'
import type { AdminAgentPendingShare, AdminAgentRow } from '../admin-agents/types'
import { withRequestCount } from './api'
import {
  ageText,
  groupRequests,
  isStale,
  peopleCount,
  sortRequests,
  summaryText,
  type ShareRequest,
} from './requests'

// “Today” is the runner's calendar day.
process.env.TZ = 'UTC'

const H = 3_600_000
const NOW = Date.parse('2026-10-08T12:00:00Z')

const make = (
  id: string,
  agent: string,
  owner: string,
  group: string,
  hoursAgo: number,
  extra: Partial<AdminAgentPendingShare> = {},
): ShareRequest => ({
  row: { id: `a-${agent}`, name: agent, owner_id: owner, owner_name: owner } as AdminAgentRow,
  request: {
    request_id: id,
    group_id: `g-${group}`,
    group,
    is_everyone: group === 'Everyone',
    member_count: 3,
    created_at: new Date(NOW - hoursAgo * H).toISOString(),
    ...extra,
  } as AdminAgentPendingShare,
})

const A = make('1', 'Alpha', 'Dana', 'Sales', 75, { severity: 'review' })
const B = make('2', 'Beta', 'Hugo', 'Everyone', 30, { severity: 'high', member_count: 49 })
const C = make('3', 'Alpha', 'Dana', 'Ops', 2, { severity: 'low', member_count: 1 })
const D = make('4', 'Gamma', 'Hugo', 'Sales', 200, { severity: null })
const ALL = [A, B, C, D]

describe('ageText', () => {
  it('reads as hours under a day and days after', () => {
    expect(ageText(10 * 60_000)).toBe('<1 h')
    expect(ageText(5 * H)).toBe('5 h')
    expect(ageText(24 * H)).toBe('1 day')
    expect(ageText(75 * H)).toBe('3 days')
  })

  it('flags two days and over', () => {
    expect(isStale(47 * H)).toBe(false)
    expect(isStale(48 * H)).toBe(true)
  })
})

describe('withRequestCount', () => {
  const tabs = [
    { label: 'All agents', href: '/admin/agents', active: false },
    { label: 'Requests', href: '/admin/agents/requests', active: true },
  ]
  it('puts the number on the Requests tab only', () => {
    expect(withRequestCount(tabs, 7).map((t) => t.count)).toEqual([undefined, 7])
  })
  it('adds nothing at zero or when unknown', () => {
    expect(withRequestCount(tabs, 0)).toEqual(tabs)
    expect(withRequestCount(tabs, null)).toEqual(tabs)
  })
})

describe('sortRequests', () => {
  it('goes oldest first, newest first, or most people first', () => {
    expect(sortRequests(ALL, 'oldest').map((r) => r.request.request_id)).toEqual([
      '4',
      '1',
      '2',
      '3',
    ])
    expect(sortRequests(ALL, 'newest').map((r) => r.request.request_id)).toEqual([
      '3',
      '2',
      '1',
      '4',
    ])
    expect(sortRequests(ALL, 'people').map((r) => r.request.request_id)).toEqual([
      '2',
      '4',
      '1',
      '3',
    ])
  })
})

describe('groupRequests', () => {
  const sorted = sortRequests(ALL, 'oldest')
  const shape = (by: Parameters<typeof groupRequests>[1]) =>
    groupRequests(sorted, by, NOW)?.map((g) => [g.label, g.rows.map((r) => r.request.request_id)])

  it('groups by severity in a fixed order, unrated last, oldest first inside', () => {
    expect(shape('severity')).toEqual([
      ['high', ['2']],
      ['review', ['1']],
      ['low', ['3']],
      ['Not rated', ['4']],
    ])
  })

  it('groups by date requested', () => {
    expect(shape('date')).toEqual([
      ['Today', ['3']],
      ['This week', ['1', '2']],
      ['Older', ['4']],
    ])
  })

  it('groups by agent, owner and audience, alphabetically', () => {
    expect(shape('agent')).toEqual([
      ['Alpha', ['1', '3']],
      ['Beta', ['2']],
      ['Gamma', ['4']],
    ])
    expect(shape('owner')).toEqual([
      ['Dana', ['1', '3']],
      ['Hugo', ['4', '2']],
    ])
    expect(shape('group')).toEqual([
      ['Everyone', ['2']],
      ['Ops', ['3']],
      ['Sales', ['4', '1']],
    ])
  })

  it('does not group for none', () => {
    expect(groupRequests(sorted, 'none', NOW)).toBeUndefined()
  })
})

describe('summaryText', () => {
  it('says how many wait, the oldest, and how many are for everyone', () => {
    expect(summaryText(ALL, NOW)).toBe('4 waiting · oldest 8 days · 1 for everyone')
    expect(summaryText([], NOW)).toBe('')
  })
})

describe('peopleCount', () => {
  const req = (member_count: number | null, is_everyone = false) =>
    ({ member_count, is_everyone }) as AdminAgentPendingShare
  it('says the owner is left out of a group count', () => {
    expect(peopleCount(req(2), 'Dana Lee')).toBe('2 people besides Dana')
    expect(peopleCount(req(1), 'Dana Lee')).toBe('1 person besides Dana')
    expect(peopleCount(req(0), 'Dana Lee')).toBe('No one besides Dana')
    expect(peopleCount(req(3), null)).toBe('3 people besides the owner')
  })
  it('counts Everyone as the whole instance, and stays empty when unknown', () => {
    expect(peopleCount(req(214, true), 'Dana')).toBe('214 people')
    expect(peopleCount(req(null), 'Dana')).toBe('')
  })
})
