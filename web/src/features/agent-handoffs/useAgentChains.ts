import { useQuery } from '@tanstack/react-query'
import { handoffKeys, type HandoffsApi } from './api'

export const useAgentChains = (api: HandoffsApi | undefined, agentId: string, enabled = true) =>
  useQuery({
    queryKey: handoffKeys.forAgent(agentId),
    queryFn: () => (api ? api.forAgent(agentId) : Promise.resolve([])),
    enabled: enabled && api !== undefined,
    retry: false,
  })
