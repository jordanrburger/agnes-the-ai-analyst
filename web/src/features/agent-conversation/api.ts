import { ApiError } from '../../api/errors'
import type { ConversationList } from './model'
import type { RunCardItem } from './runCardModel'

async function call<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    credentials: 'include',
    headers: {
      Accept: 'application/json',
      ...(body === undefined ? {} : { 'Content-Type': 'application/json' }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  if (!res.ok) throw new ApiError(`${res.status}`, res.status)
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
  instructions: async (agentId: string): Promise<string> => {
    const agent = await call<{ instructions?: string | null }>(
      'GET',
      `/api/v1/agents/${encodeURIComponent(agentId)}`,
    )
    return agent.instructions ?? ''
  },
}
