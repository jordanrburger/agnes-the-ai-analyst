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

const noop = () => {}
const handlers = { pin: noop, rename: noop, archive: noop, restore: noop, remove: noop }
const labels = (r: ChatRow) => rowMenuItems(r, handlers).map((item) => item.label)

describe('chat row menu', () => {
  it('offers archive and delete on an ordinary chat but not on the home conversation', () => {
    expect(labels(row({}))).toEqual(['Unpin', 'Rename', 'Archive', 'Delete'])
    expect(labels(row({ home: true }))).toEqual(['Unpin', 'Rename'])
  })
})
