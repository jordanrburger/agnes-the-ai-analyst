import { describe, expect, it } from 'vitest'
import { inView, ORDERINGS, viewCounts } from './filter'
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

const sorted = (rows: ChatRow[], id: string) =>
  [...rows].sort(ORDERINGS.find((o) => o.id === id)!.compare).map((r) => r.id)

describe('chats list', () => {
  it('keeps pinned chats first whatever the ordering', () => {
    const rows = [
      row({ id: 'old', updated_iso: '2026-01-01T00:00:00Z' }),
      row({ id: 'pinned', pinned: true, updated_iso: '2025-01-01T00:00:00Z' }),
      row({ id: 'new', updated_iso: '2026-09-01T00:00:00Z' }),
    ]
    expect(sorted(rows, 'recent')).toEqual(['pinned', 'new', 'old'])
    expect(sorted(rows, 'oldest')).toEqual(['pinned', 'old', 'new'])
  })

  it('puts an archived chat only under Archived and All', () => {
    const archived = row({ archived: true, pinned: true, shared: true })
    expect(inView(archived, 'active')).toBe(false)
    expect(inView(archived, 'pinned')).toBe(false)
    expect(inView(archived, 'shared')).toBe(false)
    expect(inView(archived, 'archived')).toBe(true)
    expect(inView(archived, 'all')).toBe(true)
    expect(viewCounts([archived, row({ pinned: true })])).toEqual({
      active: 1,
      pinned: 1,
      shared: 0,
      archived: 1,
      all: 2,
    })
  })
})
