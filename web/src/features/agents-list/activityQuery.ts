import type { QueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import type { ConversationActivity } from './activity'

export const ACTIVITY_KEY = ['agents-activity'] as const
export const ACTIVITY_FRESH_MS = 10_000
const RAIL_KEY = ['chat', 'rail'] as const
const NONE: ConversationActivity[] = []
const CONVERSATIONS_OFF: ReadonlySet<number> = new Set([409, 501])
const HELD_BY_OTHER_PARAMS = ['session', 'ask', 'schedule', 'drawer']

export interface ActivityRead {
  ok: boolean
  rows: ConversationActivity[]
}

export const readActivity = async (
  api: ApiClient,
  queryClient: QueryClient,
): Promise<ActivityRead> => {
  const { data, response } = await api.GET('/api/v1/agent-conversations')
  if (CONVERSATIONS_OFF.has(response.status)) return { ok: false, rows: NONE }
  if (!response.ok) throw new Error(`agent conversations: ${response.status}`)
  const rows = Array.isArray(data) ? data : NONE
  queryClient.setQueryData(RAIL_KEY, rows)
  return { ok: true, rows }
}

export const prepareOpenedAgent = (queryClient: QueryClient, api: ApiClient, canChat: boolean) => {
  if (!canChat || window.location.pathname.replace(/\/$/, '') !== '/agents') return
  const params = new URLSearchParams(window.location.search)
  const open = params.get('open')
  if (!open || HELD_BY_OTHER_PARAMS.some((key) => params.has(key))) return
  if (params.get('view') === 'templates') return
  const history = import('../chat/historyCache')
  history.catch(() => undefined)
  void queryClient
    .query({
      queryKey: ACTIVITY_KEY,
      queryFn: () => readActivity(api, queryClient),
      staleTime: ACTIVITY_FRESH_MS,
    })
    .then(async (read) => {
      const row = read.rows.find((r) => r.agent_id === open || r.agent_slug === open)
      if (!row?.session_id) return
      const { prefetchMainHistory } = await history
      return prefetchMainHistory(queryClient, api, row.session_id)
    })
    .catch(() => undefined)
}
