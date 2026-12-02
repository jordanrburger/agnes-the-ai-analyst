import { describe, expect, it } from 'vitest'
import { decisionMessage } from '../settings-changes/cardDecisions'
import { CONTINUE_MESSAGE, isAutomaticMessage } from './automaticMessage'
import { fixRequest } from './badAnswer'
import type { ChatMessage } from './model'
import { askAgainMessage } from './timedOutApproval'

const viewer = { name: 'Dana', email: 'dana@example.com' }

const sent = (text: string, extra: Partial<ChatMessage> = {}): ChatMessage => ({
  id: 'u1',
  role: 'user',
  parts: [{ type: 'text', text }],
  ...extra,
})

const decided = (id: string, action: 'confirm' | 'decline') => ({
  id,
  action,
  agentId: 'probe',
  agentName: `Agent ${id}`,
  summary: `Setting ${id}`,
  deletesAgent: false,
})

describe('isAutomaticMessage', () => {
  it('hides what a card sent for the viewer and keeps what a person wrote', () => {
    const automatic = [
      CONTINUE_MESSAGE,
      decisionMessage([decided('a', 'confirm')], null),
      decisionMessage([decided('a', 'confirm'), decided('b', 'decline')], null),
      decisionMessage([decided('a', 'confirm')], null, 40),
      'I signed in to Linear for Sales. Please continue.',
      askAgainMessage('Run the export'),
      fixRequest({ reasons: ['wrong_number'], comment: 'Q3 is off.\nCheck it.' }),
      fixRequest({ reasons: [], comment: '' }),
    ]
    for (const text of automatic) expect(isAutomaticMessage(sent(text ?? ''), viewer)).toBe(true)
    expect(isAutomaticMessage(sent('continue'), viewer)).toBe(false)
    expect(isAutomaticMessage(sent('I applied the settings change, what next?'), viewer)).toBe(
      false,
    )
    expect(
      isAutomaticMessage(sent(CONTINUE_MESSAGE, { senderEmail: 'eve@example.com' }), viewer),
    ).toBe(false)
    expect(isAutomaticMessage(sent(CONTINUE_MESSAGE, { status: 'failed' }), viewer)).toBe(false)
  })
})
