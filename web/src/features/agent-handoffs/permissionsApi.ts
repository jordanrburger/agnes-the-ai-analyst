import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type HandoffPermissionList = components['schemas']['HandoffPermissionListOut']
export type HandoffPair = components['schemas']['HandoffPairOut']
export type HandoffWaiting = components['schemas']['HandoffWaitingOut']
export type HandoffCandidate = components['schemas']['HandoffCandidateOut']

export const ownerMeta = (owner: string | null | undefined) => (owner ? `${owner}’s` : undefined)

export const handoffPermissionKeys = {
  all: ['agent-handoff-permissions'] as const,
  forAgent: (agentId: string) => ['agent-handoff-permissions', agentId] as const,
}

export const handoffPermissionsApi = (api: ApiClient) => ({
  forAgent: (agentId: string) =>
    unwrap(
      api.GET('/api/v1/agent-handoff-permissions', {
        params: { query: { agent_id: agentId } },
      }),
    ),
  allowPair: (fromAgentId: string, toAgentId: string) =>
    unwrap(
      api.POST('/api/v1/agent-handoff-permissions', {
        body: { from_agent: fromAgentId, to_agent: toAgentId },
      }),
    ),
  revokePair: (fromAgentId: string, toAgentId: string) =>
    unwrap(
      api.DELETE('/api/v1/agent-handoff-permissions/{from_agent_id}/{to_agent_id}', {
        params: { path: { from_agent_id: fromAgentId, to_agent_id: toAgentId } },
      }),
    ),
  decide: (handoffId: string, allow: boolean) =>
    unwrap(
      allow
        ? api.POST('/api/v1/agent-handoffs/{handoff_id}/allow', {
            params: { path: { handoff_id: handoffId } },
          })
        : api.POST('/api/v1/agent-handoffs/{handoff_id}/deny', {
            params: { path: { handoff_id: handoffId } },
          }),
    ),
})

export type HandoffPermissionsApi = ReturnType<typeof handoffPermissionsApi>
