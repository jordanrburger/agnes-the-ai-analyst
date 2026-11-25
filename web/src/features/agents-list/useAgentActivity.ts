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
import { ACTIVITY_FRESH_MS, ACTIVITY_KEY, readActivity, type ActivityRead } from './activityQuery'

const REFRESH_MS = 30_000
const NONE: ConversationActivity[] = []

export interface AgentActivity {
  activity: ActivityByAgent
  mainSessions: MainSessionByAgent
  byAgent: ConversationsByAgent
  conversations: boolean | undefined
  markRead: (agentId: string) => Promise<void>
  markUnread: (agentId: string) => Promise<void>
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
    queryFn: () => readActivity(api, queryClient),
    staleTime: ACTIVITY_FRESH_MS,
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
