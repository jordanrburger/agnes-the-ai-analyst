import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type HandoffChain = components['schemas']['ChainOut']
export type HandoffChainLineData = components['schemas']['AgentHandoffChain']
export type HandoffCard = components['schemas']['AgentHandoffCard']
export type HandoffPermission = components['schemas']['AgentHandoffPermission']
export type PermissionDecision = components['schemas']['PermissionDecisionOut']

export const handoffKeys = {
  all: ['agent-handoff-chains'] as const,
  forAgent: (agentId: string) => ['agent-handoff-chains', 'agent', agentId] as const,
}

export const handoffsApi = (api: ApiClient) => ({
  allow: (handoffId: string) =>
    unwrap(
      api.POST('/api/v1/agent-handoffs/{handoff_id}/allow', {
        params: { path: { handoff_id: handoffId } },
      }),
    ),
  deny: (handoffId: string) =>
    unwrap(
      api.POST('/api/v1/agent-handoffs/{handoff_id}/deny', {
        params: { path: { handoff_id: handoffId } },
      }),
    ),
  stop: (chainId: string) =>
    unwrap(
      api.POST('/api/v1/agent-handoff-chains/{chain_id}/stop', {
        params: { path: { chain_id: chainId } },
      }),
    ),
  forAgent: (agentId: string) =>
    unwrap(
      api.GET('/api/v1/agent-handoff-chains', {
        params: { query: { agent_id: agentId } },
      }),
    ).then((out) => out.data),
})

export type HandoffsApi = ReturnType<typeof handoffsApi>
