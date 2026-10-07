import { describe, expect, it } from 'vitest'
import { AGENT_FACETS } from './columns'
import type { AdminAgentRow } from './types'

const ROW = {
  id: 'a1',
  name: 'Revenue helper',
  slug: 'revenue-helper',
  role: '',
  status: 'ready',
  is_default: false,
  owner_id: 'u1',
  owner_email: 'ada@example.com',
  owner_name: 'Ada',
  owner_state: 'active',
  reach: { kind: 'all', knowledge: 0, plugins: 0 },
  shares: [],
  pending_shares: [],
  shares_known: true,
  live_tokens: 0,
  tokens_known: true,
  updated_at: null,
} as unknown as AdminAgentRow

function facetValues(key: string, row: AdminAgentRow): readonly string[] {
  const facet = AGENT_FACETS.find((f) => f.key === key)
  if (!facet) throw new Error(`no facet ${key}`)
  return facet.values(row)
}

describe('AGENT_FACETS', () => {
  it('buckets confirmed empty sharing and tokens as owner only and no live tokens', () => {
    expect(facetValues('shared', ROW)).toEqual(['Owner only'])
    expect(facetValues('tokens', ROW)).toEqual(['No live tokens'])
  })

  it('buckets unreadable sharing as Unknown, not owner only', () => {
    expect(facetValues('shared', { ...ROW, shares_known: false })).toEqual(['Unknown'])
  })

  it('buckets agents with waiting requests under Waiting for approval', () => {
    expect(facetValues('waiting', ROW)).toEqual([])
    const waiting = { ...ROW, pending_shares: [{ request_id: 'r1' }] } as unknown as AdminAgentRow
    expect(facetValues('waiting', waiting)).toEqual(['Waiting for approval'])
  })

  it('buckets unreadable tokens as Unknown, not no live tokens', () => {
    expect(facetValues('tokens', { ...ROW, tokens_known: false })).toEqual(['Unknown'])
  })
})
