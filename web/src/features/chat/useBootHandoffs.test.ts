import { describe, expect, it } from 'vitest'
import { ApiError } from '../../api/errors'
import type { PickerAgent } from './api'
import { agentLinkOutcome, findMainConversation, openMainConversation } from './useAgentLink'
import { handoffQuestion, homeFilesShortfall, seededDraft } from './useBootHandoffs'

describe('boot hand-offs', () => {
  it('warns when fewer files arrive than Home counted', () => {
    expect(homeFilesShortfall(2, 2)).toBe('none')
    expect(homeFilesShortfall(1, 2)).toBe('partial')
    expect(homeFilesShortfall(0, 2)).toBe('missing')
  })

  it('shows the handed-over question straight away only when it will be sent', () => {
    const ask = { text: 'Why?', files: 0, slot: 'home', about: null, send: false, session: null }
    expect(handoffQuestion(ask, null, '')).toBe('Why?')
    expect(handoffQuestion(ask, null, 'my notes')).toBeNull()
    expect(handoffQuestion({ ...ask, send: true }, null, 'my notes')).toBe('Why?')
    expect(handoffQuestion({ ...ask, session: 'c1' }, 'c1', '')).toBe('Why?')
    expect(handoffQuestion(ask, 'c2', '')).toBeNull()
    expect(handoffQuestion({ ...ask, text: '' }, null, '')).toBeNull()
    expect(handoffQuestion(null, null, '')).toBeNull()
    expect(handoffQuestion({ ...ask, draft: true }, null, '')).toBeNull()
  })

  it('puts a seeded question above a draft once and never twice', () => {
    expect(seededDraft('Why?', 'my notes')).toBe('Why?\n\nmy notes')
    expect(seededDraft('Why?', 'Why?\n\nmy notes')).toBeNull()
  })

  it('sends a named non-default agent to its page and an unknown one to the first session', () => {
    const agents = [
      { id: 'a1', slug: 'sales', is_default: false },
      { id: 'a2', slug: 'main', is_default: true },
    ]
    expect(agentLinkOutcome('sales', agents)).toEqual({ kind: 'open', href: '/agents?open=sales' })
    expect(agentLinkOutcome('sales', agents, false, 'Why?')).toEqual({
      kind: 'open',
      href: '/agents?open=sales&ask=Why%3F',
    })
    expect(agentLinkOutcome('main', agents)).toEqual({ kind: 'none' })
    expect(agentLinkOutcome('ghost', agents)).toEqual({ kind: 'pick', id: null, key: 'ghost' })
    expect(agentLinkOutcome('sales', agents, true)).toEqual({ kind: 'main' })
  })
})

describe('opening the main conversation from a link', () => {
  const failing = (status: number, code: string) =>
    new ApiError(String(status), status, [], { detail: code })
  const clientWith = (
    post: () => Promise<{ session_id: string }>,
    rail: () => Promise<{ session_id: string; agent_id: string; agent_slug: string }[]> = () =>
      Promise.resolve([]),
    agents: () => Promise<PickerAgent[]> = () => Promise.resolve([]),
  ) => ({ rail, agents, ensureMainConversation: post })

  it('creates the conversation when there is none yet', async () => {
    const client = clientWith(() => Promise.resolve({ session_id: 's2' }))
    await expect(openMainConversation(client, 'sales')).resolves.toBe('s2')
  })

  it('opens a listed conversation by agent id when the picker fails', async () => {
    const client = clientWith(
      () => Promise.reject(new Error('unused')),
      () => Promise.resolve([{ session_id: 's1', agent_id: 'a1', agent_slug: 'sales' }]),
      () => Promise.reject(failing(503, 'unavailable')),
    )
    await expect(findMainConversation(client, 'a1')).resolves.toBe('s1')
  })

  it('falls back to a plain chat when conversations are disabled', async () => {
    const client = clientWith(
      () => Promise.reject(new Error('unused')),
      () => Promise.reject(failing(409, 'agent_conversations_disabled')),
    )
    await expect(openMainConversation(client, 'sales')).resolves.toBeNull()
  })
})
