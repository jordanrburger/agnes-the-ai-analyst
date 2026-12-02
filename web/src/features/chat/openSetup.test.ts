import { describe, expect, it } from 'vitest'
import type { TranscriptItem } from './model'
import { openSetupIndex } from './openSetup'

const say = (role: 'user' | 'assistant', text: string): TranscriptItem => ({
  kind: 'message',
  message: {
    id: `${role}-${text.length}-${text.slice(0, 8)}`,
    role,
    parts: [{ type: 'text', text }],
  },
})

const opening = say(
  'assistant',
  'Pick one:\n\n```setup_choices\n- writes: Before any write\n- every_step: Before every step\n```',
)

describe('openSetupIndex', () => {
  it('keeps the setup choices on the opening message after a request and its answer', () => {
    const items = [opening, say('user', "what's our MRR?"), say('assistant', 'MRR is 42.')]
    expect(openSetupIndex(items)).toBe(0)
  })

  it('closes them once the person answers with a key', () => {
    const items = [opening, say('user', '2: Before every step'), say('assistant', 'Saved.')]
    expect(openSetupIndex(items)).toBe(-1)
  })

  it('keeps them after a numbered request', () => {
    const items = [opening, say('user', "1. Show last month's revenue"), say('assistant', 'Done.')]
    expect(openSetupIndex(items)).toBe(0)
  })

  it('closes them when the person pastes a listed option', () => {
    const items = [opening, say('user', '2. Before every step'), say('assistant', 'Saved.')]
    expect(openSetupIndex(items)).toBe(-1)
  })

  it('moves them to a later reply that asks again', () => {
    const items = [opening, say('user', 'watch churn weekly'), opening]
    expect(openSetupIndex(items)).toBe(2)
  })
})
