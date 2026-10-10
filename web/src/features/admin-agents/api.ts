import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  AdminAgentsInventory,
  AdminAgentTokensRevoked,
  AgentShareHistory,
  GroupMember,
  ShareDecision,
  SharePreview,
} from './types'

export function adminAgentsApi(api: ApiClient) {
  return {
    list: (): Promise<AdminAgentsInventory> => unwrap(api.GET('/api/admin/agents')),
    revokeTokens: (agent_id: string): Promise<AdminAgentTokensRevoked> =>
      unwrap(
        api.POST('/api/admin/agents/{agent_id}/revoke-tokens', {
          params: { path: { agent_id } },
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
