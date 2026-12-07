import type { QueryClient } from '@tanstack/react-query'
import type { Middleware } from 'openapi-fetch'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export const AGENT_OPEN_FRESH_MS = 10_000

export const agentDetailKey = (agentId: string) => ['agent-detail', agentId] as const

export const agentWorkflowsUsingKey = (agentId: string) =>
  ['agent-workflows-using', agentId] as const

export const agentReachKey = (agentId: string) => ['agent-reach', agentId] as const

export const AGENT_REACH_FRESH_MS = 5_000

export const agentReachQuery = <T>(agentId: string, queryFn: () => Promise<T>) => ({
  queryKey: agentReachKey(agentId),
  queryFn,
  staleTime: AGENT_REACH_FRESH_MS,
})

export const fetchAgentDetail = (queryClient: QueryClient, api: ApiClient, agentId: string) =>
  queryClient.fetchQuery({
    queryKey: agentDetailKey(agentId),
    queryFn: () =>
      unwrap(api.GET('/api/v1/agents/{agent_id}', { params: { path: { agent_id: agentId } } })),
    staleTime: AGENT_OPEN_FRESH_MS,
    retry: false,
  })

export const forgetAgentDetail = (queryClient: QueryClient, agentId: string) =>
  queryClient.removeQueries({ queryKey: agentDetailKey(agentId) })

const AGENT_PATH = /^\/api\/(?:v1|admin)\/agents\/([^/]+)(?:\/([^/]+))?/

const KEEPS_AGENT = new Set([
  'conversation',
  'topics',
  'threads',
  'tasks',
  'share-preview',
  'duplicate',
  'template',
])

export const refreshAgentOnWrite = (queryClient: QueryClient): Middleware => ({
  onResponse: ({ request, response }) => {
    if (request.method === 'GET' || request.method === 'HEAD' || !response.ok) return undefined
    const [, id, sub] = AGENT_PATH.exec(new URL(request.url).pathname) ?? []
    if (!id || (sub && KEEPS_AGENT.has(sub))) return undefined
    const agentId = decodeURIComponent(id)
    forgetAgentDetail(queryClient, agentId)
    void queryClient.invalidateQueries({ queryKey: agentReachKey(agentId) })
    void queryClient.invalidateQueries({ queryKey: agentWorkflowsUsingKey(agentId) })
    return undefined
  },
})
