import { describe, expect, it } from 'vitest'
import { addDecision, type CardDecision, decisionMessage } from './cardDecisions'

const decided = (
  id: string,
  action: CardDecision['action'],
  deletesAgent = false,
): CardDecision => ({
  id,
  action,
  agentId: id === 'own' ? 'chat-agent' : 'probe',
  deletesAgent,
})

describe('decisionMessage', () => {
  it('tells the chat agent about cards decided in its chat, except deleting the chat agent itself', () => {
    expect(decisionMessage([decided('a', 'confirm', true)], 'chat-agent')).toBe(
      'I applied the change on its card.',
    )
    const several = addDecision(
      addDecision([decided('a', 'confirm'), decided('b', 'decline')], decided('c', 'confirm')),
      decided('a', 'confirm'),
    )
    expect(decisionMessage(several, 'chat-agent')).toBe(
      'I applied 2 changes and declined 1 change on their cards.',
    )
    expect(decisionMessage([decided('own', 'confirm', true)], 'chat-agent')).toBeNull()
  })
})
