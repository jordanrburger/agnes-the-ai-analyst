import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { AGENT_CONVERSATIONS_UPDATED } from '../chat/railBridge'
import {
  activityByAgent,
  mainSessionByAgent,
  type ActivityByAgent,
  type ConversationActivity,
  type MainSessionByAgent,
} from './activity'

const ACTIVITY_KEY = ['agents-activity'] as const
const REFRESH_MS = 30_000
const NONE: ConversationActivity[] = []
const CONVERSATIONS_OFF: ReadonlySet<number> = new Set([409, 501])

export interface AgentActivity {
  activity: ActivityByAgent
  mainSessions: MainSessionByAgent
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
      if (CONVERSATIONS_OFF.has(response.status)) return { ok: false, rows: NONE }
      if (!response.ok) throw new Error(`agent conversations: ${response.status}`)
      return { ok: true, rows: Array.isArray(data) ? data : NONE }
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
  const conversations = query.data?.ok ?? (query.isError ? true : undefined)
  return { activity, mainSessions, conversations }
}
