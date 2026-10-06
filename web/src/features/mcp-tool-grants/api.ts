import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { AddGrantRequest, MCPToolDetail, MCPToolGrantResult, UserGroup } from './types'

export function mcpToolGrantsApi(api: ApiClient) {
  return {
    tool: (tool_id: string): Promise<MCPToolDetail> =>
      unwrap(api.GET('/api/admin/mcp-tools/{tool_id}', { params: { path: { tool_id } } })),
    groups: (): Promise<UserGroup[]> => unwrap(api.GET('/api/admin/groups')),
    grant: (tool_id: string, body: AddGrantRequest): Promise<MCPToolGrantResult> =>
      unwrap(
        api.POST('/api/admin/mcp-tools/{tool_id}/grants', {
          params: { path: { tool_id } },
          body,
        }),
      ),
    revoke: (tool_id: string, group_id: string) =>
      unwrap(
        api.DELETE('/api/admin/mcp-tools/{tool_id}/grants/{group_id}', {
          params: { path: { tool_id, group_id } },
        }),
      ),
  }
}
