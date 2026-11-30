import { describe, expect, it } from 'vitest'
import { addDecision, type CardDecision, decisionMessage } from './cardDecisions'

const decided = (
  id: string,
  action: CardDecision['action'],
  agentId = 'probe',
  deletesAgent = false,
): CardDecision => ({
  id,
  action,
  agentId,
  agentName: `Agent ${id}`,
  summary: `Setting ${id}`,
  deletesAgent,
})

describe('decisionMessage', () => {
  it('names every decided card for the chat agent, except deleting the chat agent itself', () => {
    const one = decisionMessage([decided('a', 'confirm', 'probe', true)], 'chat-agent')
    expect(one).toContain('Agent a')
    expect(one).toContain('Setting a')
    const several = decisionMessage(
      addDecision([decided('a', 'confirm'), decided('b', 'decline')], decided('a', 'confirm')),
      'chat-agent',
    )
    expect(several?.match(/Agent a/g)).toHaveLength(1)
    expect(several).toContain('Agent b')
    expect(decisionMessage([decided('a', 'confirm')], 'chat-agent', 20)).toBeNull()
    const short = decisionMessage([decided('a', 'confirm')], 'chat-agent', 40)
    expect(short).not.toBeNull()
    expect([...(short ?? '')].length).toBeLessThanOrEqual(40)
    expect(
      decisionMessage([decided('own', 'confirm', 'chat-agent', true)], 'chat-agent'),
    ).toBeNull()
  })
})
