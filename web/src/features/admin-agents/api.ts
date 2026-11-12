import type { ApiClient } from '../../api/client'
import { irreversible, unwrap } from '../../api/errors'
import type {
  AdminAgentsInventory,
  AdminAgentTokensRevoked,
  AdminAgentTransferred,
  AgentShareHistory,
  GroupMember,
  ShareDecision,
  SharePreview,
} from './types'

export function adminAgentsApi(api: ApiClient) {
  return {
    list: (): Promise<AdminAgentsInventory> => unwrap(api.GET('/api/admin/agents')),
    revokeTokens: (agent_id: string): Promise<AdminAgentTokensRevoked> =>
      irreversible(
        api.POST('/api/admin/agents/{agent_id}/revoke-tokens', {
          params: { path: { agent_id } },
        }),
      ),
    transfer: (agent_id: string, new_owner_user_id: string): Promise<AdminAgentTransferred> =>
      unwrap(
        api.POST('/api/admin/agents/{agent_id}/transfer-ownership', {
          params: { path: { agent_id } },
          body: { new_owner_user_id },
        }),
      ),
    remove: (agent_id: string): Promise<unknown> =>
      unwrap(api.DELETE('/api/admin/agents/{agent_id}', { params: { path: { agent_id } } })),
    history: (agent_id: string): Promise<AgentShareHistory> =>
      unwrap(
        api.GET('/api/admin/agents/{agent_id}/sharing-history', {
          params: { path: { agent_id } },
        }),
      ),
    sharePreview: (agent_id: string, group_id: string, all = false): Promise<SharePreview> =>
      unwrap(
        api.GET('/api/admin/agents/{agent_id}/share-preview', {
          params: { path: { agent_id }, query: { group_id, ...(all ? { all: true } : {}) } },
        }),
      ),
    instructions: async (agent_id: string): Promise<string> => {
      const agent = (await unwrap(
        api.GET('/api/v1/agents/{agent_id}', { params: { path: { agent_id } } }),
      )) as { instructions?: string | null } | null
      return agent?.instructions?.trim() ?? ''
    },
    groupMembers: (group_id: string): Promise<GroupMember[]> =>
      unwrap(
        api.GET('/api/admin/groups/{group_id}/members', {
          params: { path: { group_id } },
        }),
      ),
    decide: (request_id: string, decision: ShareDecision, note?: string): Promise<unknown> =>
      unwrap(
        api.PATCH('/api/admin/share-requests/{request_id}', {
          params: { path: { request_id } },
          body: { decision, ...(note ? { note } : {}) },
        }),
      ),
  }
}
