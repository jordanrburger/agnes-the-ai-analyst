import { useQuery } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { handoffKeys, type HandoffChain, type HandoffsApi } from './api'

const CHAIN_REFRESH_MS = 15_000

export const switchedOff = (error: unknown) => error instanceof ApiError && error.status === 404

export const useAgentChains = (api: HandoffsApi | undefined, agentId: string, enabled = true) =>
  useQuery({
    queryKey: handoffKeys.forAgent(agentId),
    queryFn: () => (api ? api.forAgent(agentId) : Promise.resolve([])),
    enabled: enabled && api !== undefined,
    retry: false,
    refetchInterval: (query) => (switchedOff(query.state.error) ? false : CHAIN_REFRESH_MS),
  })

export const shownChains = (query: { data?: HandoffChain[]; error: unknown }): HandoffChain[] =>
  switchedOff(query.error) ? [] : (query.data ?? [])
