import { useQuery } from '@tanstack/react-query'
import { handoffKeys, type HandoffsApi } from './api'

const CHAIN_REFRESH_MS = 15_000

export const useAgentChains = (api: HandoffsApi | undefined, agentId: string, enabled = true) =>
  useQuery({
    queryKey: handoffKeys.forAgent(agentId),
    queryFn: () => (api ? api.forAgent(agentId) : Promise.resolve([])),
    enabled: enabled && api !== undefined,
    retry: false,
    refetchInterval: (query) => ((query.state.data?.length ?? 0) > 0 ? CHAIN_REFRESH_MS : false),
  })
