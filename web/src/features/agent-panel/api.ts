import { useQuery } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type AgentPanel = components['schemas']['AgentPanelOut']
export type PanelTab = AgentPanel['tabs'][number]
export type AgentComputer = components['schemas']['AgentComputerOut']

export const panelKeys = {
  one: (agentId: string) => ['agent-panel', agentId] as const,
  computer: (slug: string) => ['agent-panel', 'computer', slug] as const,
}

export function agentPanelApi(api: ApiClient) {
  return {
    get: (agentId: string) =>
      unwrap(
        api.GET('/api/v1/agents/{agent_id}/panel', {
          params: { path: { agent_id: agentId } },
        }),
      ),
    computer: (slug: string): Promise<AgentComputer> =>
      unwrap(api.GET('/api/v1/agents/{slug}/computer', { params: { path: { slug } } })),
    startComputer: (slug: string): Promise<AgentComputer> =>
      unwrap(api.POST('/api/v1/agents/{slug}/computer/start', { params: { path: { slug } } })),
    hibernateComputer: (slug: string): Promise<AgentComputer> =>
      unwrap(api.POST('/api/v1/agents/{slug}/computer/hibernate', { params: { path: { slug } } })),
    setAdminTools: (agentId: string, enabled: boolean) =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}/admin-tools', {
          params: { path: { agent_id: agentId } },
          body: { enabled },
        }),
      ),
    assignComputer: (agentId: string, computer: string) =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}', {
          params: { path: { agent_id: agentId } },
          body: { computer },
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
