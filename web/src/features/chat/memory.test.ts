import { describe, expect, it } from 'vitest'
import type { SessionRow } from './api'
import { memoryHint, memoryState } from './memory'

const row = (patch: Partial<SessionRow>): SessionRow =>
  ({
    id: 'c1',
    agent_is_default: true,
    memory_off: false,
    ...patch,
  }) as SessionRow

const base = { on: true, chatId: null, row: undefined, hasTurns: false, agentPicked: false }

describe('memoryHint', () => {
  it('counts saved notes and explains the off state', () => {
    expect(memoryHint(false, 1)).toBe('Using your 1 saved note.')
    expect(memoryHint(false, 4)).toBe('Using your 4 saved notes.')
    expect(memoryHint(false, 0)).toBe('')
    expect(memoryHint(true, 4)).toBe("This chat won't use your saved notes or suggest new ones.")
  })
})

describe('memoryState', () => {
  it('lets a new plain chat choose', () => {
    expect(memoryState({ ...base, pendingOff: true })).toMatchObject({
      canToggle: true,
      off: true,
    })
  })

  it('adopts the stored choice of a reopened chat without turns and locks the toggle', () => {
    const state = memoryState({
      ...base,
      chatId: 'c1',
      row: row({ memory_off: true }),
      pendingOff: false,
    })
    expect(state).toMatchObject({ inPlay: true, canToggle: false, off: true })
  })

  it('shows the header label once the chat has turns', () => {
    const state = memoryState({
      ...base,
      chatId: 'c1',
      row: row({ memory_off: true }),
      hasTurns: true,
      pendingOff: false,
    })
    expect(state).toMatchObject({ inPlay: false, headerOff: true })
  })

  it('stays out of the way for a named agent or when memory is off for the instance', () => {
    expect(memoryState({ ...base, agentPicked: true, pendingOff: true }).inPlay).toBe(false)
    expect(memoryState({ ...base, on: false, pendingOff: true }).inPlay).toBe(false)
  })
})
