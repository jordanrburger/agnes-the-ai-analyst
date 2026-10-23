import { describe, expect, it } from 'vitest'
import { agentGroups, postKey, type SessionRecency } from './agentChoices'
import type { PickerAgent } from './api'

const agent = (over: Partial<PickerAgent> & { id: string }): PickerAgent => ({
  slug: over.id,
  status: 'ready',
  mine: true,
  ...over,
})

const session = (agentId: string, at: string): SessionRecency => ({
  agent_id: agentId,
  last_message_at: at,
})

describe('agentGroups', () => {
  const agents = [
    agent({ id: 'a', name: 'Alpha', role: 'Finance' }),
    agent({ id: 'b', name: 'Beta' }),
    agent({ id: 'c', name: 'Gamma', mine: false, owner_name: 'Dana' }),
    agent({ id: 'd', name: 'Draft', status: 'draft' }),
  ]

  it('ranks by recent use, drops drafts and splits shared agents', () => {
    const groups = agentGroups(agents, [session('b', '2026-01-02')], 'Agnes', '')
    expect(groups.own.map((c) => c.label)).toEqual(['Beta', 'Alpha'])
    expect(groups.shared.map((c) => c.label)).toEqual(['Gamma'])
    expect(groups.entry?.label).toBe('Agnes')
  })

  it('filters on name, role and owner', () => {
    expect(agentGroups(agents, [], 'Agnes', 'financ').own.map((c) => c.id)).toEqual(['a'])
    expect(agentGroups(agents, [], 'Agnes', 'dana').shared.map((c) => c.id)).toEqual(['c'])
    expect(agentGroups(agents, [], 'Agnes', 'zzz').entry).toBeNull()
  })
})

describe('postKey', () => {
  it('posts shared agents by id and own agents by slug', () => {
    expect(postKey(agent({ id: 'x', slug: 'mine' }))).toBe('mine')
    expect(postKey(agent({ id: 'x', slug: 'mine', mine: false }))).toBe('x')
  })
})
