import type { TopicItem } from '../agent-conversation/model'
import type { ConversationActivity } from './activity'

const KEY = 'agnes.agents.topicsExpanded'

export type TopicExpansion = Readonly<Record<string, boolean>>

export function readTopicExpansion(): TopicExpansion {
  try {
    const raw = window.localStorage.getItem(KEY)
    const parsed: unknown = raw ? JSON.parse(raw) : {}
    if (!parsed || typeof parsed !== 'object') return {}
    return Object.fromEntries(
      Object.entries(parsed as Record<string, unknown>).filter(
        (entry): entry is [string, boolean] => typeof entry[1] === 'boolean',
      ),
    )
  } catch {
    return {}
  }
}

export function withTopicExpansion(
  choices: TopicExpansion,
  agentId: string,
  expanded: boolean,
): TopicExpansion {
  const next = { ...choices, [agentId]: expanded }
  try {
    window.localStorage.setItem(KEY, JSON.stringify(next))
  } catch {
    return next
  }
  return next
}

export const topicsExpanded = (
  agentId: string,
  openId: string | undefined,
  choices: TopicExpansion,
): boolean => choices[agentId] ?? agentId === openId

export function openTopicsOf(conversation: ConversationActivity | undefined): TopicItem[] {
  return (conversation?.topics ?? []).map((topic) => ({
    session_id: topic.session_id,
    kind: 'topic',
    title: topic.title ?? null,
    unread: topic.unread,
    closed_at: null,
    message_count: 0,
  }))
}
