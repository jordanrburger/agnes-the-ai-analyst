import { ApiError } from '../../api/errors'
import type { ConversationList, TopicItem } from './model'
import type { RunCardItem } from './runCardModel'
import { sessionFetch } from '../../api/sessionExpiry'

async function call<T>(
  method: 'GET' | 'POST' | 'PATCH' | 'DELETE',
  path: string,
  body?: unknown,
): Promise<T> {
  const res = await sessionFetch(path, {
    method,
    credentials: 'include',
    headers: {
      Accept: 'application/json',
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    const body = (await res.json().catch(() => null)) as { detail?: unknown } | null
    throw new ApiError(`${res.status}`, res.status, [], body?.detail, body ?? '')
  }
  if (res.status === 204) return undefined as T
  return (await res.json()) as T
}

export interface RunCard {
  run_id: string
  headline: string | null
  body: string | null
  summary: string | null
  files: { name: string; url: string; kind: string }[]
}

export interface SessionFile {
  path: string
  name: string
  size_bytes: number
  modified_at?: string | null
}

export interface SessionFiles {
  files: SessionFile[]
  truncated: boolean
}

export const DONE_TOPICS_KEY = 'agent-topics-done'

const base = (ref: string) => `/api/chat/agents/${encodeURIComponent(ref)}`

async function topicPages(agentId: string, filter: string): Promise<TopicItem[]> {
  const items: TopicItem[] = []
  let cursor: string | null = null
  do {
    const after: string = cursor ? `&cursor=${encodeURIComponent(cursor)}` : ''
    const page: { data: TopicItem[]; has_more?: boolean; next_cursor?: string | null } = await call(
      'GET',
      `/api/v1/agents/${encodeURIComponent(agentId)}/threads?limit=200${filter}${after}`,
    )
    items.push(...page.data.filter((t) => t.kind === 'topic'))
    cursor = page.has_more ? (page.next_cursor ?? null) : null
  } while (cursor)
  return items
}

export const conversationApi = {
  list: (ref: string): Promise<ConversationList> => call('GET', `${base(ref)}/conversations`),
  run: (ref: string, runId: string): Promise<RunCard> =>
    call('GET', `${base(ref)}/runs/${encodeURIComponent(runId)}`),
  files: (sessionId: string): Promise<SessionFiles> =>
    call('GET', `/api/chat/sessions/${encodeURIComponent(sessionId)}/files`),
  conversationRuns: (ref: string, sessionId: string): Promise<{ items: RunCardItem[] }> =>
    call('GET', `${base(ref)}/runs?session_id=${encodeURIComponent(sessionId)}`),
  topics: (agentId: string): Promise<TopicItem[]> => topicPages(agentId, ''),
  doneTopics: (agentId: string): Promise<TopicItem[]> => topicPages(agentId, '&closed_only=true'),
  updateTopic: (
    sessionId: string,
    body: { closed?: boolean; title?: string },
  ): Promise<TopicItem> =>
    call('PATCH', `/api/v1/agent-threads/${encodeURIComponent(sessionId)}`, body),
  newTopic: (agentId: string, title?: string | null): Promise<TopicItem> =>
    call('POST', `/api/v1/agents/${encodeURIComponent(agentId)}/topics`, title ? { title } : {}),
  deleteTopic: (sessionId: string): Promise<void> =>
    call('DELETE', `/api/v1/agent-threads/${encodeURIComponent(sessionId)}`),
  continueTopic: (
    sessionId: string,
    throughTurnId: string,
  ): Promise<TopicItem & { copied: number }> =>
    call('POST', `/api/v1/agent-threads/${encodeURIComponent(sessionId)}/continue`, {
      through_turn_id: throughTurnId,
    }),
  instructions: async (agentId: string): Promise<string> => {
    const agent = await call<{ instructions?: string | null }>(
      'GET',
      `/api/v1/agents/${encodeURIComponent(agentId)}`,
    )
    return agent.instructions ?? ''
  },
}
