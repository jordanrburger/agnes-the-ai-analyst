import { useQuery } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { handoffKeys, type HandoffsApi } from './api'

const CHAIN_REFRESH_MS = 15_000

const switchedOff = (error: unknown) => error instanceof ApiError && error.status === 404

export const useAgentChains = (api: HandoffsApi | undefined, agentId: string, enabled = true) =>
  useQuery({
    queryKey: handoffKeys.forAgent(agentId),
    queryFn: () => (api ? api.forAgent(agentId) : Promise.resolve([])),
    enabled: enabled && api !== undefined,
    retry: false,
    refetchInterval: (query) => (switchedOff(query.state.error) ? false : CHAIN_REFRESH_MS),
  })
