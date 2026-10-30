import { describe, expect, it } from 'vitest'
import {
  deriveIndicator,
  railSessions,
  shouldNotify,
  type SessionRow,
  type SessionStatus,
} from './model'

const row = (over: Partial<SessionRow>): SessionRow =>
  ({
    id: 'x',
    message_count: 2,
    pinned: false,
    unattended: false,
    agent_is_default: true,
    ...over,
  }) as SessionRow
const status = (over: Partial<SessionStatus>): SessionStatus => ({
  chat_id: 'c',
  state: 'idle',
  ...over,
})

describe('railSessions', () => {
  it('splits pins from recents and drops empty, named-agent, background and agent-thread rows', () => {
    const sessions = [
      row({ id: 'pin', pinned: true, unattended: true }),
      row({ id: 'recent' }),
      row({ id: 'empty', message_count: 0 }),
      row({ id: 'named', agent_is_default: false }),
      row({ id: 'run', unattended: true }),
      row({ id: 'topic', agent_thread: 'topic' }),
    ]
    const split = railSessions(sessions, true)
    expect(split.pinned.map((s) => s.id)).toEqual(['pin'])
    expect(split.recent.map((s) => s.id)).toEqual(['recent'])
    expect(split.shown).toBe(3)
    expect(railSessions(sessions, false).shown).toBe(4)
  })
})

describe('status rules', () => {
  it('shows a finished turn until it is seen, and never a cancellation', () => {
    const done = status({ outcome: 'completed', at: '2026-10-29T10:00:00Z' })
    expect(deriveIndicator(done, null)).toBe('done')
    expect(deriveIndicator(done, '2026-10-29T10:00:00Z')).toBeNull()
    expect(deriveIndicator(status({ outcome: 'cancelled' }), null)).toBeNull()
    expect(deriveIndicator(status({ state: 'awaiting_answer' }), null)).toBe('attention')
  })

  it('notifies on a change into needing you, not on the first snapshot or the open chat', () => {
    const base = { enabled: true, currentChatId: null, visible: true, focused: true }
    const asking = status({ state: 'awaiting_approval' })
    expect(shouldNotify({ ...base, status: asking, prev: status({ state: 'running' }) })).toBe(true)
    expect(shouldNotify({ ...base, status: asking, prev: null })).toBe(false)
    expect(
      shouldNotify({
        ...base,
        currentChatId: 'c',
        status: asking,
        prev: status({ state: 'running' }),
      }),
    ).toBe(false)
  })
})
