import { describe, expect, it } from 'vitest'
import type { AgentIndexRow } from '../agents-list/model'
import { canAddConnection } from './access'

const agent = (over: Partial<AgentIndexRow> = {}): AgentIndexRow => ({
  id: 'a1',
  name: 'Reporter',
  listed: true,
  status: 'ready',
  asking: 0,
  attention: 0,
  counts: { knowledge: 0, tools: 0, schedules: 0 },
  deletable: true,
  editable: true,
  failed: false,
  ingredients: [],
  is_default: false,
  mine: true,
  ownership: { kind: 'mine', owner_active: true, via_everyone: false, via_groups: [] },
  personal_agent: false,
  running: false,
  stuck: false,
  tools_unavailable: 0,
  voice_enabled: false,
  ...over,
})

describe('canAddConnection', () => {
  it('offers the entry only on an agent the person owns and may edit', () => {
    expect(canAddConnection(agent())).toBe(true)
    expect(canAddConnection(agent({ personal_agent: true }))).toBe(true)
    expect(
      canAddConnection(
        agent({
          mine: false,
          ownership: { kind: 'shared', owner_active: true, via_everyone: true, via_groups: [] },
        }),
      ),
    ).toBe(false)
    expect(canAddConnection(agent({ editable: false }))).toBe(false)
    expect(canAddConnection(agent({ is_default: true }))).toBe(false)
    expect(canAddConnection(null)).toBe(false)
  })
})
