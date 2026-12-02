import { describe, expect, it } from 'vitest'
import { cardMsgId, isAutomaticMessage } from './automaticMessage'
import type { ChatMessage } from './model'

const viewer = { name: 'Dana', email: 'dana@example.com' }
const TEXT = 'I applied the settings change for Keboola agent (Schedules) on its card.'

const sent = (clientMsgId: string, extra: Partial<ChatMessage> = {}): ChatMessage => ({
  id: 'u1',
  role: 'user',
  parts: [{ type: 'text', text: TEXT }],
  clientMsgId,
  ...extra,
})

describe('isAutomaticMessage', () => {
  it('hides only what a card sent for the viewer, with nothing else attached', () => {
    expect(isAutomaticMessage(sent(cardMsgId()), viewer)).toBe(true)
    expect(isAutomaticMessage(sent(cardMsgId(), { senderEmail: viewer.email }), viewer)).toBe(true)
    expect(isAutomaticMessage(sent(crypto.randomUUID()), viewer)).toBe(false)
    expect(isAutomaticMessage(sent(cardMsgId(), { status: 'failed' }), viewer)).toBe(false)
    expect(isAutomaticMessage(sent(cardMsgId(), { senderEmail: 'eve@example.com' }), viewer)).toBe(
      false,
    )
    expect(
      isAutomaticMessage(sent(cardMsgId(), { attachedArtifacts: ['Q3 report'] }), viewer),
    ).toBe(false)
  })
})
