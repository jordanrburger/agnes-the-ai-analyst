import { describe, expect, it } from 'vitest'
import { startState } from './startState'

const OPS = { site: 'acme.atlassian.net', project: 'OPS' }

describe('startState', () => {
  it('arms with the kind the latest saved version declares, not the active one', () => {
    const state = startState({
      armed: false,
      declared_event: OPS,
      latest_start: 'webhook',
      active_start: 'jira',
    })
    expect(state.armJira).toBe(false)
  })

  it('does not suggest re-arming before a saved Jira start is activated', () => {
    const state = startState({
      armed: true,
      provider: 'agnes',
      pending_event: OPS,
      latest_start: 'jira',
      active_start: 'webhook',
    })
    expect(state.jira).toBe(false)
    expect(state.rearmNote).toBe(false)
    expect(state.pendingNote).toBe(
      'The saved version starts on OPS on acme.atlassian.net. Activate it, then turn the start off and on again.',
    )
  })

  it('asks to arm again when the active start no longer matches the armed provider', () => {
    const state = startState({
      armed: true,
      provider: 'agnes',
      declared_event: OPS,
      latest_start: 'jira',
      active_start: 'jira',
    })
    expect(state.rearmNote).toBe(true)
    expect(state.pendingNote).toBeNull()
  })

  it('follows the armed provider for the layout', () => {
    const state = startState({
      armed: true,
      provider: 'jira',
      latest_start: 'webhook',
      active_start: 'webhook',
    })
    expect(state.jira).toBe(true)
  })

  it('only asks to turn the start off when the saved version drops it', () => {
    const state = startState({
      armed: true,
      provider: 'jira',
      declared_event: { site: 'acme.atlassian.net', project: 'SUP' },
      pending_event: null,
      latest_start: null,
      active_start: 'jira',
    })
    expect(state.pendingNote).toBe(
      'The saved version no longer has this start. Activate it, then turn the start off.',
    )
    expect(state.rearmNote).toBe(false)
  })
})
