import { describe, expect, it } from 'vitest'
import type { ChatMessage, TranscriptItem } from './model'
import { lastCleanTurn } from './useDecisionOffer'

const message = (role: ChatMessage['role'], extra: Partial<ChatMessage> = {}): TranscriptItem => ({
  kind: 'message',
  message: { id: `${role}-${extra.turnId ?? 'x'}`, role, parts: [], ...extra },
})

describe('lastCleanTurn', () => {
  it('names the finished answer a card may follow', () => {
    expect(lastCleanTurn([message('user'), message('assistant', { turnId: 't1' })])).toBe('t1')
  })

  it('offers no card after a failed or stopped answer', () => {
    const failed: TranscriptItem = {
      kind: 'notice',
      notice: { id: 'n1', tone: 'error', text: 'That answer failed.' },
    }
    expect(
      lastCleanTurn([message('user'), message('assistant', { turnId: 't1' }), failed]),
    ).toBeNull()
    expect(
      lastCleanTurn([message('user'), message('assistant', { turnId: 't1', stopRequested: true })]),
    ).toBeNull()
  })
})
