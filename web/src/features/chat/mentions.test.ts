import { describe, expect, it } from 'vitest'
import { agentMentions, mentionCommands } from './mentions'

describe('agent mentions', () => {
  it('offers named agents, not the default one or the one being talked to, as the token the handoff rails read', () => {
    const items = agentMentions(
      [
        { id: 'a1', name: 'Run Status', slug: 'run-status' },
        { id: 'a2', name: 'Agnes', is_default: true },
        { id: 'a3', name: 'Weekly Recap', slug: 'weekly-recap' },
      ],
      'a3',
    )
    expect(mentionCommands(items).map((c) => c.value)).toEqual(['@Run Status [agent:run-status]'])
    expect(mentionCommands(items, 'zzz')).toEqual([])
    expect(mentionCommands(items, 'status run').map((c) => c.label)).toEqual(['Run Status'])
  })
})
