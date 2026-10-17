import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type AgentPanel = components['schemas']['AgentPanelOut']
export type PanelTab = AgentPanel['tabs'][number]

export const panelKeys = {
  one: (agentId: string) => ['agent-panel', agentId] as const,
}

export function agentPanelApi(api: ApiClient) {
  return {
    get: (agentId: string) =>
      unwrap(
        api.GET('/api/v1/agents/{agent_id}/panel', {
          params: { path: { agent_id: agentId } },
        }),
      ),
  }
}

export type AgentPanelApi = ReturnType<typeof agentPanelApi>

export function useAgentPanelData(api: AgentPanelApi, agentId: string) {
  return useQuery({
    queryKey: panelKeys.one(agentId),
    queryFn: () => api.get(agentId),
    retry: false,
    staleTime: 0,
    gcTime: 0,
    refetchOnMount: 'always',
  })
}
