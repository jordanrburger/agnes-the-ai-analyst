import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { AdminAgentsInventory, AdminAgentTokensRevoked } from './types'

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
  }
}
