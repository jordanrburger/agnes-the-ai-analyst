import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { AGENT_CONVERSATIONS_UPDATED } from '../chat/railBridge'
import { activityByAgent, type ActivityByAgent, type ConversationActivity } from './activity'

const ACTIVITY_KEY = ['agents-activity'] as const
const REFRESH_MS = 30_000
const NONE: ConversationActivity[] = []

export interface AgentActivity {
  activity: ActivityByAgent
  conversations: boolean | undefined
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
      return { ok: response.ok, rows: response.ok && Array.isArray(data) ? data : NONE }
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
  const conversations = query.isError ? false : query.data?.ok
  return { activity, conversations }
}
