import { describe, expect, it } from 'vitest'
import { AGENT_FACETS, reachWords } from './columns'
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
  it('buckets confirmed empty sharing and tokens as Private and no live tokens', () => {
    expect(facetValues('shared', ROW)).toEqual(['Private'])
    expect(facetValues('tokens', ROW)).toEqual(['No live tokens'])
  })

  it('buckets sharing in the shared vocabulary', () => {
    const finance = {
      group_id: 'g1',
      group: 'Finance',
      is_everyone: false,
      requirement: 'available',
    }
    const everyone = {
      group_id: 'g0',
      group: 'Everyone',
      is_everyone: true,
      requirement: 'available',
    }
    expect(facetValues('shared', { ...ROW, shares: [finance] })).toEqual(['Groups'])
    expect(facetValues('shared', { ...ROW, shares: [finance, everyone] })).toEqual(['Everyone'])
    const facet = AGENT_FACETS.find((f) => f.key === 'shared')
    expect(facet?.label).toBe('Sharing')
  })

  it('buckets unreadable sharing as Unknown, not owner only', () => {
    expect(facetValues('shared', { ...ROW, shares_known: false })).toEqual(['Unknown'])
  })

  it('buckets agents with waiting requests under Waiting for approval', () => {
    expect(facetValues('waiting', ROW)).toEqual([])
    const waiting = { ...ROW, pending_shares: [{ request_id: 'r1' }] } as unknown as AdminAgentRow
    expect(facetValues('waiting', waiting)).toEqual(['Only these'])
  })

  it('buckets unreadable tokens as Unknown, not no live tokens', () => {
    expect(facetValues('tokens', { ...ROW, tokens_known: false })).toEqual(['Unknown'])
  })
})

function withReach(
  reach: Record<string, unknown>,
  extra: Record<string, unknown> = {},
): AdminAgentRow {
  return {
    ...ROW,
    owner_name: 'Dana Novak',
    reach: {
      kind: 'narrowed',
      knowledge: 0,
      plugins: 0,
      tables_mode: 'selected',
      plugins_mode: 'selected',
      connections_mode: 'selected',
      memory_mode: 'selected',
      ...reach,
    },
    ...extra,
  } as unknown as AdminAgentRow
}

describe('reachWords', () => {
  it('says an open agent reaches everything its owner can', () => {
    expect(reachWords(withReach({ kind: 'all' }))).toEqual({
      text: 'Everything Dana can reach',
      extra: null,
    })
  })

  it('lists what the owner attached by kind', () => {
    const row = withReach({
      knowledge: 3,
      plugins: 3,
      packages: 2,
      collections: 1,
      skills: 2,
      connections: 1,
    })
    expect(reachWords(row).text).toBe(
      'Only what Dana attached: 3 data sources, 2 skills, 1 connection',
    )
    expect(facetValues('reach', row)).toEqual(['Only what was attached'])
  })

  it('says when nothing is attached yet', () => {
    const row = withReach({})
    expect(reachWords(row)).toEqual({ text: 'Nothing attached yet', extra: null })
    expect(facetValues('reach', row)).toEqual(['Nothing attached yet'])
  })

  it('names the areas left open', () => {
    const open = withReach({ tables_mode: 'all', memory_mode: 'all' })
    expect(reachWords(open).text).toBe('Everything Dana can reach in data and memory, nothing else')
    expect(facetValues('reach', open)).toEqual(['Everything in some areas'])
    expect(reachWords(withReach({ skills: 1, plugins: 1, tables_mode: 'all' }))).toEqual({
      text: 'Only what Dana attached: 1 skill',
      extra: 'Plus everything Dana can reach in data',
    })
  })

  it('uses a platform agent owner by its full name', () => {
    const row = withReach({ kind: 'all' }, { owner_name: 'Memory Curator', owner_state: 'system' })
    expect(reachWords(row).text).toBe('Everything Memory Curator can reach')
  })
})
