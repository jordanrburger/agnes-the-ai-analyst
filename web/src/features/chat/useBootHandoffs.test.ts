import { describe, expect, it } from 'vitest'
import { agentLinkOutcome } from './useAgentLink'
import {
  HOME_FILES_MISSING_COPY,
  HOME_FILES_PARTIAL_COPY,
  homeFilesCopy,
  seededDraft,
} from './useBootHandoffs'

describe('boot hand-offs', () => {
  it('warns when fewer files arrive than Home counted', () => {
    expect(homeFilesCopy(2, 2)).toBeNull()
    expect(homeFilesCopy(1, 2)).toBe(HOME_FILES_PARTIAL_COPY)
    expect(homeFilesCopy(0, 2)).toBe(HOME_FILES_MISSING_COPY)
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
    expect(agentLinkOutcome('main', agents)).toEqual({ kind: 'none' })
    expect(agentLinkOutcome('ghost', agents)).toEqual({ kind: 'pick', id: null, key: 'ghost' })
  })
})
