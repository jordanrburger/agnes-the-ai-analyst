import type { QueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import type { ConversationActivity } from './activity'

export const ACTIVITY_KEY = ['agents-activity'] as const
export const ACTIVITY_FRESH_MS = 10_000
const RAIL_KEY = ['chat', 'rail'] as const
const NONE: ConversationActivity[] = []
const CONVERSATIONS_OFF: ReadonlySet<number> = new Set([409, 501])
const HELD_BY_OTHER_PARAMS = ['session', 'ask', 'schedule', 'drawer']
const HINT_PREFIX = 'agnes.agentMainSessions:'

let hintOwner: string | null = null

const hintKey = (owner: string) => `${HINT_PREFIX}${owner}`

const readHints = (owner: string): Record<string, string> => {
  try {
    const raw = localStorage.getItem(hintKey(owner))
    const parsed: unknown = raw ? JSON.parse(raw) : null
    if (!parsed || typeof parsed !== 'object') return {}
    return Object.fromEntries(
      Object.entries(parsed).filter(
        (entry): entry is [string, string] => typeof entry[1] === 'string',
      ),
    )
  } catch {
    return {}
  }
}

const writeHints = (owner: string, rows: readonly ConversationActivity[]) => {
  const hints: Record<string, string> = {}
  for (const row of rows) {
    if (!row.session_id) continue
    hints[row.agent_id] = row.session_id
    if (row.agent_slug) hints[row.agent_slug] = row.session_id
  }
  try {
    localStorage.setItem(hintKey(owner), JSON.stringify(hints))
  } catch {
    return
  }
}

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
  if (hintOwner) writeHints(hintOwner, rows)
  return { ok: true, rows }
}

export const prepareOpenedAgent = (
  queryClient: QueryClient,
  api: ApiClient,
  canChat: boolean,
  userId: string | null | undefined,
) => {
  hintOwner = userId || null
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
  const hinted = hintOwner ? readHints(hintOwner)[open] : undefined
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
