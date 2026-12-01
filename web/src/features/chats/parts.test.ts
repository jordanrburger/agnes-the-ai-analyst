import { describe, expect, it } from 'vitest'
import { rowMenuItems } from './parts'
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
    pinned: true,
    archived: false,
    home: false,
    status: 'active',
    search: 'chat',
    last_message_preview: '',
    ...over,
  }
}

function reachable(r: ChatRow) {
  const called = new Set<string>()
  const handlers = {
    pin: () => called.add('pin'),
    rename: () => called.add('rename'),
    archive: () => called.add('archive'),
    restore: () => called.add('restore'),
    remove: () => called.add('remove'),
  }
  for (const item of rowMenuItems(r, handlers)) item.onSelect?.()
  return called
}

describe('chat row menu', () => {
  it.each(['archive', 'remove'])(
    'reaches %s on an ordinary chat but not on the home conversation',
    (action) => {
      expect(reachable(row({})).has(action)).toBe(true)
      expect(reachable(row({ home: true })).has(action)).toBe(false)
    },
  )
})
