import { describe, expect, it } from 'vitest'
import { chatGroups, inView, ORDERINGS, viewCounts } from './filter'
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
    const counts = viewCounts([archived, row({})])
    expect(counts.archived).toBe(1)
    expect(counts.active).toBe(1)
  })

  it('lists pinned chats first, then the rest by day, and drops days when sorted by name', () => {
    const now = new Date(2026, 9, 15, 14, 0)
    const iso = (days: number) => new Date(2026, 9, 15 + days, 9).toISOString()
    const rows = [
      row({ id: 'pin', pinned: true, updated_iso: iso(-40) }),
      row({ id: 'today', updated_iso: iso(0) }),
      row({ id: 'yesterday', updated_iso: iso(-1) }),
      row({ id: 'month', updated_iso: iso(-9) }),
    ]
    const shape = (ordering: string) =>
      chatGroups(rows, ordering, 'active', now).map((g) => [g.label, g.rows.map((r) => r.id)])
    expect(shape('recent')).toEqual([
      ['Pinned', ['pin']],
      ['Today', ['today']],
      ['Yesterday', ['yesterday']],
      ['Earlier this month', ['month']],
    ])
    expect(shape('name')).toEqual([[undefined, ['pin', 'today', 'yesterday', 'month']]])
  })
})
