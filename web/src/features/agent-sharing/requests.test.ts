import { describe, expect, it } from 'vitest'
import type { AdminAgentPendingShare, AdminAgentRow } from '../admin-agents/types'
import { ageText, isStale, requestNews, requestRisks, riskFacetValues } from './requests'
import { withRequestCount } from './api'

const H = 3_600_000

describe('ageText', () => {
  it('reads as hours under a day and days after', () => {
    expect(ageText(10 * 60_000)).toBe('<1 h')
    expect(ageText(5 * H)).toBe('5 h')
    expect(ageText(23.9 * H)).toBe('23 h')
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

describe('request list signals', () => {
  const row = {
    owner_name: 'Hugo Lindqvist',
    owner_state: 'active',
    status: 'ready',
    reach: {
      kind: 'narrowed',
      knowledge: 0,
      plugins: 0,
      packages: 1,
      skills: 2,
      tables_mode: 'selected',
      connections_mode: 'selected',
    },
  } as unknown as AdminAgentRow
  const req = (extra: Partial<AdminAgentPendingShare> = {}) =>
    ({ group: 'Finance', is_everyone: false, ...extra }) as AdminAgentPendingShare
  const open = {
    ...row,
    reach: { ...row.reach, tables_mode: 'all', connections_mode: 'all' },
  } as unknown as AdminAgentRow

  it('flags what changes data and what acts as the owner, in short labels', () => {
    const risks = requestRisks(row, req({ can_change_data: true, acts_as_owner: true }))
    expect(risks.map((r) => r.label)).toEqual(['Changes data', 'As Hugo'])
  })

  it('shortens the open-access risks and leaves Everyone to its own column', () => {
    const labels = requestRisks(open, req({ is_everyone: true })).map((r) => r.label)
    expect(labels).toEqual(['All data, all connections'])
    const dataOnly = { ...row, reach: { ...row.reach, tables_mode: 'all' } } as AdminAgentRow
    expect(requestRisks(dataOnly, req()).map((r) => r.label)).toEqual(['All data'])
  })

  it('says how many are new out of the total, or that nothing is', () => {
    expect(requestNews(row, req({ new_count: 4, total_count: 6 }))).toEqual({
      label: '4 new of 6',
      tone: 'new',
    })
    expect(requestNews(row, req({ new_count: 0, total_count: 7 }))).toEqual({
      label: 'Nothing new',
      tone: 'none',
    })
    expect(requestNews(row, req({ new_count: 0, total_count: 0 })).label).toBe('Nothing attached')
  })

  it('falls back to the typed counts without a summary', () => {
    expect(requestNews(row, req()).label).toBe('1 package, 2 skills')
  })

  it('lists the risk facet values, Shared with everyone and Draft agent included', () => {
    const draft = { ...row, status: 'draft' } as AdminAgentRow
    expect(riskFacetValues(draft, req({ is_everyone: true, can_change_data: true }))).toEqual([
      'Changes data',
      'Shared with everyone',
      'Draft agent',
    ])
  })
})
