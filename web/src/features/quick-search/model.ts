import { agentHref } from '../../chrome/history/model'
import { momentText } from '../../patterns/moment'
import { foldText, matchesAllTerms } from '../../patterns/quickFilter'
import type { PickerAgent, RailConversation } from '../chat/api'
import type { PastTurn, QuickSources } from './api'

export type QuickKind = 'agent' | 'page' | 'conversation' | 'message' | 'ask'

export interface QuickItem {
  kind: QuickKind
  key: string
  title: string
  sub: string
  href: string
  haystack: string[]
}

export interface QuickGroup {
  kind: QuickKind
  label: string
  items: QuickItem[]
}

export const MIN_MESSAGE_CHARS = 2
export const MESSAGE_DELAY_MS = 300
const GROUP_LIMIT: Record<QuickKind, number> = {
  agent: 6,
  page: 6,
  conversation: 6,
  message: 8,
  ask: 1,
}
const SNIPPET_CHARS = 140

export const KIND_WORD: Record<QuickKind, string> = {
  agent: 'Agent',
  page: 'Page',
  conversation: 'Conversation',
  message: 'Message',
  ask: 'New chat',
}

const GROUP_LABEL: Record<QuickKind, string> = {
  agent: 'Agents',
  page: 'Pages',
  conversation: 'Conversations',
  message: 'Messages',
  ask: 'Ask',
}

const line = (parts: (string | null | undefined)[]) => parts.filter(Boolean).join(' · ')

const flatText = (text: string) => text.replace(/\s+/g, ' ').trim()

export const searchesMessages = (query: string) => query.trim().length >= MIN_MESSAGE_CHARS

export const groupLabel = (kind: QuickKind) => GROUP_LABEL[kind]

const agentItem = (agent: PickerAgent & { name: string }): QuickItem => ({
  kind: 'agent',
  key: `agent:${agent.id}`,
  title: agent.name,
  sub: agent.role ?? '',
  href: agentHref(agent.id),
  haystack: [agent.name, agent.role ?? ''],
})

const named = (agent: PickerAgent): agent is PickerAgent & { name: string } => !!agent.name

export const agentItems = (sources: QuickSources): QuickItem[] =>
  sources.agents.filter(named).map(agentItem)

export const pageItems = (sources: QuickSources): QuickItem[] =>
  (sources.pages ?? []).flatMap((section) =>
    [...section.items, ...(section.more ?? [])].map((page) => ({
      kind: 'page' as const,
      key: `page:${section.app_slug}:${page.tab_id}`,
      title: page.label,
      sub: line([section.label, section.label === section.app_name ? null : section.app_name]),
      href: page.href,
      haystack: [page.label, section.label, section.app_name],
    })),
  )

const conversationItem =
  (now: Date) =>
  (row: RailConversation): QuickItem => {
    const preview = flatText(row.last_message_preview ?? '')
    return {
      kind: 'conversation',
      key: `conversation:${row.session_id}`,
      title: row.agent_name,
      sub: line([preview, momentText(row.last_message_at, now, { withDay: true })]),
      href: agentHref(row.agent_id, row.session_id),
      haystack: [row.agent_name, preview],
    }
  }

export const conversationItems = (sources: QuickSources, now: Date): QuickItem[] =>
  sources.conversations.filter((row) => row.last_message_at).map(conversationItem(now))

export const snippet = (text: string, query: string, max = SNIPPET_CHARS): string => {
  const flat = flatText(text)
  if (flat.length <= max) return flat
  const folded = foldText(flat)
  const hits = foldText(query)
    .split(/\s+/)
    .filter(Boolean)
    .map((term) => folded.indexOf(term))
    .filter((at) => at >= 0)
  const hit = hits.length ? Math.min(...hits) : 0
  const start = Math.max(0, Math.min(hit - Math.floor(max / 3), flat.length - max))
  const cut = flat.slice(start, start + max).trim()
  return `${start > 0 ? '…' : ''}${cut}${start + max < flat.length ? '…' : ''}`
}

const messageHref = (turn: PastTurn, agentOf: Map<string, string>): string => {
  const agentId = agentOf.get(turn.conversation_id)
  return agentId
    ? agentHref(agentId, turn.conversation_id)
    : `/chat?session=${encodeURIComponent(turn.conversation_id)}`
}

export const messageItems = (
  turns: readonly PastTurn[],
  query: string,
  conversations: readonly RailConversation[],
  now: Date,
): QuickItem[] => {
  const agentOf = new Map(conversations.map((row) => [row.session_id, row.agent_id]))
  const agentName = new Map(conversations.map((row) => [row.session_id, row.agent_name]))
  return turns.map((turn) => {
    const title = snippet(turn.text, query)
    const where =
      turn.conversation_title || agentName.get(turn.conversation_id) || 'Earlier conversation'
    return {
      kind: 'message',
      key: `message:${turn.message_id}`,
      title,
      sub: line([
        where === title ? null : where,
        momentText(turn.created_at, now, { withDay: true }),
      ]),
      href: messageHref(turn, agentOf),
      haystack: [],
    }
  })
}

const rank = (item: QuickItem, folded: string): number => {
  if (foldText(item.title).startsWith(folded)) return 0
  if (matchesAllTerms(item.title, folded)) return 1
  return 2
}

export const rankItems = (items: readonly QuickItem[], query: string): QuickItem[] => {
  const folded = foldText(query.trim())
  return items
    .filter((item) => matchesAllTerms(item.haystack, folded))
    .map((item, index) => ({ item, index, score: rank(item, folded) }))
    .sort((a, b) => a.score - b.score || a.index - b.index)
    .map(({ item }) => item)
}

export const askItem = (query: string, brand: string): QuickItem => {
  const question = query.trim()
  return {
    kind: 'ask',
    key: 'ask',
    title: `Ask ${brand}: ${question}`,
    sub: '',
    href: `/chat?q=${encodeURIComponent(question)}`,
    haystack: [],
  }
}

export const quickGroups = (
  query: string,
  local: {
    agents: readonly QuickItem[]
    conversations: readonly QuickItem[]
    pages?: readonly QuickItem[]
  },
  messages: readonly QuickItem[],
  ask: QuickItem | null = null,
): QuickGroup[] => {
  if (!query.trim()) return []
  const lists: [QuickKind, QuickItem[]][] = [
    ['agent', rankItems(local.agents, query)],
    ['page', rankItems(local.pages ?? [], query)],
    ['conversation', rankItems(local.conversations, query)],
    ['message', searchesMessages(query) ? [...messages] : []],
    ['ask', ask ? [ask] : []],
  ]
  return lists
    .map(([kind, items]) => ({
      kind,
      label: GROUP_LABEL[kind],
      items: items.slice(0, GROUP_LIMIT[kind]),
    }))
    .filter((group) => group.items.length > 0)
}

export const flatItems = (groups: readonly QuickGroup[]): QuickItem[] =>
  groups.flatMap((group) => group.items)

export const moveHighlight = (index: number, delta: number, count: number): number => {
  if (count === 0) return -1
  if (index < 0) return delta > 0 ? 0 : count - 1
  return (index + delta + count) % count
}
