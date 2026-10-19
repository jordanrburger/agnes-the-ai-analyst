import { ApiError } from '../../api/errors'
import type { ConversationList, TopicItem } from './model'
import type { RunCardItem } from './runCardModel'

async function call<T>(method: 'GET' | 'POST' | 'PATCH', path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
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
    throw new ApiError(`${res.status}`, res.status, [], body?.detail)
  }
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

const base = (ref: string) => `/api/chat/agents/${encodeURIComponent(ref)}`

export const conversationApi = {
  list: (ref: string): Promise<ConversationList> => call('GET', `${base(ref)}/conversations`),
  run: (ref: string, runId: string): Promise<RunCard> =>
    call('GET', `${base(ref)}/runs/${encodeURIComponent(runId)}`),
  files: (sessionId: string): Promise<SessionFiles> =>
    call('GET', `/api/chat/sessions/${encodeURIComponent(sessionId)}/files`),
  conversationRuns: (ref: string, sessionId: string): Promise<{ items: RunCardItem[] }> =>
    call('GET', `${base(ref)}/runs?session_id=${encodeURIComponent(sessionId)}`),
  topics: async (agentId: string): Promise<TopicItem[]> => {
    const page = await call<{ data: TopicItem[] }>(
      'GET',
      `/api/v1/agents/${encodeURIComponent(agentId)}/threads?limit=50`,
    )
    return page.data.filter((t) => t.kind === 'topic')
  },
  doneTopics: async (agentId: string): Promise<TopicItem[]> => {
    const page = await call<{ data: TopicItem[] }>(
      'GET',
      `/api/v1/agents/${encodeURIComponent(agentId)}/threads?closed_only=true&limit=50`,
    )
    return page.data.filter((t) => t.kind === 'topic')
  },
  updateTopic: (
    sessionId: string,
    body: { closed?: boolean; title?: string },
  ): Promise<TopicItem> =>
    call('PATCH', `/api/v1/agent-threads/${encodeURIComponent(sessionId)}`, body),
  newTopic: (agentId: string, title: string): Promise<TopicItem> =>
    call('POST', `/api/v1/agents/${encodeURIComponent(agentId)}/topics`, { title }),
  instructions: async (agentId: string): Promise<string> => {
    const agent = await call<{ instructions?: string | null }>(
      'GET',
      `/api/v1/agents/${encodeURIComponent(agentId)}`,
    )
    return agent.instructions ?? ''
  },
}
