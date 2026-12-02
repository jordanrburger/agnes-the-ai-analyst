import type { QueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { guardOn } from '../../bootstrap'
import type { ConversationActivity } from './activity'
import { forgetSessionHints, readSessionHints, rememberSessionHints } from './sessionHints'

export const ACTIVITY_KEY = ['agents-activity'] as const
export const ACTIVITY_FRESH_MS = 10_000
const RAIL_KEY = ['chat', 'rail'] as const
const NONE: ConversationActivity[] = []
const CONVERSATIONS_OFF: ReadonlySet<number> = new Set([409, 501])
const HELD_BY_OTHER_PARAMS = ['session', 'ask', 'schedule', 'drawer']
let hintOwner: string | null = null

export interface ActivityRead {
  ok: boolean
  rows: ConversationActivity[]
}

export const readActivity = async (
  api: ApiClient,
  queryClient: QueryClient,
): Promise<ActivityRead> => {
  if (!guardOn('agent_conversations')) {
    forgetSessionHints()
    return { ok: false, rows: NONE }
  }
  const { data, response } = await api.GET('/api/v1/agent-conversations')
  if (CONVERSATIONS_OFF.has(response.status)) {
    forgetSessionHints()
    return { ok: false, rows: NONE }
  }
  if (!response.ok) throw new Error(`agent conversations: ${response.status}`)
  const rows = Array.isArray(data) ? data : NONE
  queryClient.setQueryData(RAIL_KEY, rows)
  if (hintOwner) rememberSessionHints(hintOwner, rows)
  return { ok: true, rows }
}

export const prepareOpenedAgent = (
  queryClient: QueryClient,
  api: ApiClient,
  canChat: boolean,
  userId: string | null | undefined,
) => {
  hintOwner = userId || null
  forgetSessionHints(hintOwner)
  if (!canChat || window.location.pathname.replace(/\/$/, '') !== '/agents') return
  const params = new URLSearchParams(window.location.search)
  const open = params.get('open')
  if (!open || HELD_BY_OTHER_PARAMS.some((key) => params.has(key))) return
  if (params.get('view') === 'templates') return
  import('./AgentChat').catch(() => undefined)
  const history = import('../chat/historyCache')
  history.catch(() => undefined)
  const prefetch = (sessionId: string) =>
    history
      .then(({ prefetchMainHistory }) => prefetchMainHistory(queryClient, api, sessionId))
      .catch(() => undefined)
  const hinted = hintOwner ? readSessionHints(hintOwner)[open] : undefined
  if (hinted) void prefetch(hinted)
  void queryClient
    .query({
      queryKey: ACTIVITY_KEY,
      queryFn: () => readActivity(api, queryClient),
      staleTime: ACTIVITY_FRESH_MS,
    })
    .then((read) => {
      const row = read.rows.find((r) => r.agent_id === open || r.agent_slug === open)
      if (row?.session_id && row.session_id !== hinted) return prefetch(row.session_id)
    })
    .catch(() => undefined)
}
