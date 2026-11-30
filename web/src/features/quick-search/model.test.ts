import { describe, expect, it } from 'vitest'
import type { RailConversation } from '../chat/api'
import type { PastTurn, QuickSources } from './api'
import {
  agentItems,
  askItem,
  conversationItems,
  messageItems,
  pageItems,
  moveHighlight,
  quickGroups,
  snippet,
} from './model'

const NOW = new Date('2026-11-09T12:00:00Z')

const conversation = (agentId: string, name: string, preview: string): RailConversation => ({
  agent_id: agentId,
  agent_name: name,
  agent_slug: agentId,
  agent_post_seq: 0,
  read_seq: 0,
  is_default: false,
  is_personal_agent: false,
  session_id: `s-${agentId}`,
  unread: false,
  last_message_at: '2026-11-09T09:00:00Z',
  last_message_preview: preview,
})

const sources: QuickSources = {
  agents: [
    { id: 'fin', name: 'Finance Analyst', role: 'Answers revenue questions' },
    { id: 'rev', name: 'Revenue Région Bot', role: null },
    { id: 'ops', name: 'Ops Helper', role: 'Watches the pipelines' },
    { id: 'blank', name: null },
  ],
  conversations: [
    conversation('ops', 'Ops Helper', 'The revenue pipeline failed overnight'),
    { ...conversation('idle', 'Idle Agent', ''), last_message_at: null },
  ],
}

const turn = (id: string, conversationId: string, text: string): PastTurn => ({
  conversation_id: conversationId,
  conversation_title: null,
  created_at: '2026-11-08T09:00:00Z',
  message_id: id,
  role: 'assistant',
  score: 1,
  text,
  truncated: false,
})

const local = { agents: agentItems(sources), conversations: conversationItems(sources, NOW) }

describe('quick search', () => {
  it('ranks title-prefix matches first, folds case and accents, and requires every word', () => {
    const groups = quickGroups('REVENUE', local, [])
    expect(groups.map((group) => [group.label, group.items.map((item) => item.title)])).toEqual([
      ['Agents', ['Revenue Région Bot', 'Finance Analyst']],
      ['Conversations', ['Ops Helper']],
    ])
    expect(quickGroups('region bot', local, []).flatMap((g) => g.items.map((i) => i.key))).toEqual([
      'agent:rev',
    ])
  })

  it('links agents and their conversations to the Agents page and skips empty conversations', () => {
    expect(local.agents.map((item) => item.href)).toEqual([
      '/agents?open=fin',
      '/agents?open=rev',
      '/agents?open=ops',
    ])
    expect(local.conversations.map((item) => item.href)).toEqual(['/agents?open=ops&session=s-ops'])
  })

  it('opens a message in its agent conversation when it has one, else in chat', () => {
    const items = messageItems(
      [turn('m1', 's-ops', 'pipeline'), turn('m2', 'c-9', 'pipeline')],
      'pipeline',
      sources.conversations,
      NOW,
    )
    expect(items.map((item) => item.href)).toEqual([
      '/agents?open=ops&session=s-ops',
      '/chat?session=c-9',
    ])
    expect(items[0]?.sub.startsWith('Ops Helper')).toBe(true)
  })

  it('searches messages only from two characters and shows nothing for a blank query', () => {
    const messages = messageItems([turn('m1', 'c-1', 'r')], 'r', [], NOW)
    expect(quickGroups('r', local, messages).some((group) => group.kind === 'message')).toBe(false)
    expect(quickGroups('  ', local, messages)).toEqual([])
  })

  it('cuts a long message around the first matching word', () => {
    const cut = snippet(`${'a'.repeat(300)} the forecast moved ${'b'.repeat(300)}`, 'forecast', 60)
    expect(cut).toContain('forecast')
    expect(cut.startsWith('…') && cut.endsWith('…')).toBe(true)
  })

  it('moves the highlight across all rows and wraps', () => {
    expect([
      moveHighlight(-1, 1, 3),
      moveHighlight(-1, -1, 3),
      moveHighlight(2, 1, 3),
      moveHighlight(0, -1, 3),
      moveHighlight(0, 1, 0),
    ]).toEqual([0, 2, 0, 2, -1])
  })

  it('offers asking the question as a new chat after every search result', () => {
    const ask = askItem('  what is our MRR?  ', 'Agnes')
    expect(ask).toMatchObject({
      title: 'Ask Agnes: what is our MRR?',
      href: '/chat?q=what%20is%20our%20MRR%3F',
    })
    expect(quickGroups('revenue', local, [], ask).map((group) => group.kind)).toEqual([
      'agent',
      'conversation',
      'ask',
    ])
    expect(quickGroups('nothing like this', local, [], ask).map((group) => group.kind)).toEqual([
      'ask',
    ])
  })
})

describe('pageItems', () => {
  it('lists every page of an app menu section, the menu name as context', () => {
    const page = (tab: string, label: string) => ({
      tab_id: tab,
      label,
      path: `/app/${tab}`,
      href: `/apps/view/finance?tab=${tab}`,
    })
    const items = pageItems({
      agents: [],
      conversations: [],
      pages: [
        {
          app_slug: 'finance',
          app_name: 'Finance app',
          label: 'Financial',
          items: [page('income', 'Income statement')],
          more: [page('adjust', 'Manual adjustments')],
        },
      ],
    })
    expect(items.map((item) => [item.title, item.sub, item.href])).toEqual([
      ['Income statement', 'Financial · Finance app', '/apps/view/finance?tab=income'],
      ['Manual adjustments', 'Financial · Finance app', '/apps/view/finance?tab=adjust'],
    ])
    const groups = quickGroups('manual', { agents: [], conversations: [], pages: items }, [])
    expect(groups.map((group) => [group.label, group.items.length])).toEqual([['Pages', 1]])
  })
})
