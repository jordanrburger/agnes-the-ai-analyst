import { describe, expect, it } from 'vitest'
import { agentMentions, mentionCommands } from './mentions'

describe('agent mentions', () => {
  it('offers named agents, not the default one, as the token the handoff rails read', () => {
    const items = agentMentions([
      { id: 'a1', name: 'Run Status', slug: 'run-status' },
      { id: 'a2', name: 'Agnes', is_default: true },
    ])
    expect(mentionCommands(items).map((c) => c.value)).toEqual(['@Run Status [agent:run-status]'])
    expect(mentionCommands(items, 'zzz')).toEqual([])
  })
})
