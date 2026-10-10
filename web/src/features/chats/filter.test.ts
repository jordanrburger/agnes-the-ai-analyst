import { describe, expect, it } from 'vitest'
import { inStatus, matchesSearch, sortChats } from './filter'
import type { ChatRow } from './types'

function row(over: Partial<ChatRow>): ChatRow {
  return {
    id: 'x',
    title: 'Chat',
    href: '/chat/x',
    agent_label: 'Agnes',
    agent_key: 'default',
    agent_initials: '',
    agent_kind: 'default',
    surface: 'web',
    surface_label: 'Web',
    unattended: false,
    updated_iso: '2026-10-01T00:00:00Z',
    pinned: false,
    archived: false,
    shared: false,
    owned: true,
    status: 'active',
    search: 'chat',
    ...over,
  } as ChatRow
}

describe('chats list', () => {
  it('keeps pinned chats first whatever the sort', () => {
    const rows = [
      row({ id: 'old', updated_iso: '2026-01-01T00:00:00Z' }),
      row({ id: 'pinned', pinned: true, updated_iso: '2025-01-01T00:00:00Z' }),
      row({ id: 'new', updated_iso: '2026-09-01T00:00:00Z' }),
    ]
    expect(sortChats(rows, 'updated_desc').map((r) => r.id)).toEqual(['pinned', 'new', 'old'])
    expect(sortChats(rows, 'updated_asc').map((r) => r.id)).toEqual(['pinned', 'old', 'new'])
  })

  it('splits active from archived and searches case-insensitively', () => {
    const archived = row({ archived: true, search: 'Quarterly Revenue' })
    expect(inStatus(archived, 'active')).toBe(false)
    expect(inStatus(archived, 'archived')).toBe(true)
    expect(inStatus(archived, 'all')).toBe(true)
    expect(matchesSearch(archived, '  revenue ')).toBe(true)
    expect(matchesSearch(archived, 'churn')).toBe(false)
  })
})
