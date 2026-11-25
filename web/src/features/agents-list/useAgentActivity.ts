import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { AGENT_CONVERSATIONS_UPDATED } from '../chat/railBridge'
import {
  activityByAgent,
  conversationsByAgent,
  mainSessionByAgent,
  readMarker,
  type ActivityByAgent,
  type ConversationActivity,
  type ConversationsByAgent,
  type MainSessionByAgent,
} from './activity'

const ACTIVITY_KEY = ['agents-activity'] as const
const RAIL_KEY = ['chat', 'rail'] as const
const REFRESH_MS = 30_000
const NONE: ConversationActivity[] = []
const CONVERSATIONS_OFF: ReadonlySet<number> = new Set([409, 501])

export interface AgentActivity {
  activity: ActivityByAgent
  mainSessions: MainSessionByAgent
  byAgent: ConversationsByAgent
  conversations: boolean | undefined
  markRead: (agentId: string) => Promise<void>
  markUnread: (agentId: string) => Promise<void>
}

interface ActivityRead {
  ok: boolean
  rows: ConversationActivity[]
}

const isActivity = (row: unknown): row is ConversationActivity =>
  typeof row === 'object' && row !== null && 'agent_id' in row && typeof row.agent_id === 'string'

const rowsFrom = (event: Event): ConversationActivity[] | null => {
  if (!(event instanceof CustomEvent)) return null
  const detail: unknown = event.detail
  if (typeof detail !== 'object' || detail === null || !('rows' in detail)) return null
  return Array.isArray(detail.rows) ? detail.rows.filter(isActivity) : null
}

export function useAgentActivity(api: ApiClient, enabled: boolean): AgentActivity {
  const queryClient = useQueryClient()
  const query = useQuery({
    queryKey: ACTIVITY_KEY,
    enabled,
    queryFn: async (): Promise<ActivityRead> => {
      const { data, response } = await api.GET('/api/v1/agent-conversations')
      if (CONVERSATIONS_OFF.has(response.status)) return { ok: false, rows: NONE }
      if (!response.ok) throw new Error(`agent conversations: ${response.status}`)
      const rows = Array.isArray(data) ? data : NONE
      queryClient.setQueryData(RAIL_KEY, rows)
      return { ok: true, rows }
    },
    refetchInterval: REFRESH_MS,
    meta: { errorShownInline: true },
  })
  useEffect(() => {
    if (!enabled) return
    const onUpdated = (event: Event) => {
      const rows = rowsFrom(event)
      if (rows) queryClient.setQueryData<ActivityRead>(ACTIVITY_KEY, { ok: true, rows })
      else void queryClient.invalidateQueries({ queryKey: ACTIVITY_KEY })
    }
    document.addEventListener(AGENT_CONVERSATIONS_UPDATED, onUpdated)
    return () => document.removeEventListener(AGENT_CONVERSATIONS_UPDATED, onUpdated)
  }, [enabled, queryClient])
  const rows = query.data?.rows ?? NONE
  const activity = useMemo(() => activityByAgent(rows), [rows])
  const mainSessions = useMemo(() => mainSessionByAgent(rows), [rows])
  const byAgent = useMemo(() => conversationsByAgent(rows), [rows])
  const conversations = query.data?.ok ?? (query.isError ? true : undefined)
  const settle = useCallback(
    async (agentId: string, unread: boolean, response: Response) => {
      if (!response.ok) throw new Error(`agent conversation: ${response.status}`)
      queryClient.setQueryData<ActivityRead>(ACTIVITY_KEY, (prev) =>
        prev
          ? {
              ...prev,
              rows: prev.rows.map((row) =>
                row.agent_id === agentId ? { ...row, read_seq: readMarker(row, unread) } : row,
              ),
            }
          : prev,
      )
      document.dispatchEvent(new CustomEvent(AGENT_CONVERSATIONS_UPDATED))
    },
    [queryClient],
  )
  const markRead = useCallback(
    async (agentId: string) => {
      const seq = Math.max(0, byAgent.get(agentId)?.agent_post_seq ?? 0)
      const { response } = await api.POST('/api/v1/agents/{agent_id}/conversation/read', {
        params: { path: { agent_id: agentId } },
        body: { seq },
      })
      await settle(agentId, false, response)
    },
    [api, byAgent, settle],
  )
  const markUnread = useCallback(
    async (agentId: string) => {
      const { response } = await api.POST('/api/v1/agents/{agent_id}/conversation/unread', {
        params: { path: { agent_id: agentId } },
      })
      await settle(agentId, true, response)
    },
    [api, settle],
  )
  return { activity, mainSessions, byAgent, conversations, markRead, markUnread }
}
