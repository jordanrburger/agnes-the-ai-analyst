import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  CreateToolRequest,
  MCPMaterializeResult,
  MCPSourceDetail,
  MCPSourceInstructions,
  MCPSourceTestResult,
  MCPToolProposal,
  MemberAccess,
  MySecretStatus,
  MySecretTest,
  UpdateMCPSourceRequest,
  UpdateToolRequest,
} from './types'

export function mcpSourceDetailApi(api: ApiClient) {
  const source = (source_id: string) => ({ params: { path: { source_id } } })
  const tool = (tool_id: string) => ({ params: { path: { tool_id } } })
  return {
    get: (
      source_id: string,
      query: { connected?: string; connect_error?: string } = {},
    ): Promise<MCPSourceDetail> =>
      unwrap(
        api.GET('/api/admin/mcp-sources/{source_id}', {
          params: { path: { source_id }, query },
        }),
      ),
    memberAccess: (source_id: string): Promise<MemberAccess> =>
      unwrap(api.GET('/api/admin/mcp-sources/{source_id}/member-access', source(source_id))),
    setMemberAccess: (source_id: string, group_ids: string[], allow_writes: boolean) =>
      unwrap(
        api.PUT('/api/admin/mcp-sources/{source_id}/member-access', {
          ...source(source_id),
          body: { group_ids, allow_writes },
        }),
      ),
    update: (source_id: string, body: UpdateMCPSourceRequest) =>
      unwrap(api.PUT('/api/admin/mcp-sources/{source_id}', { ...source(source_id), body })),
    test: (source_id: string): Promise<MCPSourceTestResult> =>
      unwrap(api.POST('/api/admin/mcp-sources/{source_id}/test', source(source_id))),
    setSecret: (source_id: string, value: string) =>
      unwrap(
        api.PUT('/api/admin/mcp-sources/{source_id}/secret', {
          ...source(source_id),
          body: { value },
        }),
      ),
    clearSecret: (source_id: string) =>
      unwrap(api.DELETE('/api/admin/mcp-sources/{source_id}/secret', source(source_id))),
    mySecret: (source_id: string): Promise<MySecretStatus> =>
      unwrap(api.GET('/api/mcp/sources/{source_id}/my-secret', source(source_id))),
    setMySecret: (source_id: string, value: string) =>
      unwrap(
        api.PUT('/api/mcp/sources/{source_id}/my-secret', {
          ...source(source_id),
          body: { value },
        }),
      ),
    clearMySecret: (source_id: string) =>
      unwrap(api.DELETE('/api/mcp/sources/{source_id}/my-secret', source(source_id))),
    testMySecret: (source_id: string): Promise<MySecretTest> =>
      unwrap(api.POST('/api/mcp/sources/{source_id}/my-secret/test', source(source_id))),
    disconnectOAuth: (source_id: string) =>
      unwrap(api.DELETE('/api/mcp/sources/{source_id}/oauth/connection', source(source_id))),
    classify: async (source_id: string): Promise<MCPToolProposal[]> =>
      (await unwrap(api.POST('/api/admin/mcp-sources/{source_id}/classify', source(source_id))))
        .proposals,
    createTool: (body: CreateToolRequest) => unwrap(api.POST('/api/admin/mcp-tools', { body })),
    updateTool: (tool_id: string, body: UpdateToolRequest) =>
      unwrap(api.PUT('/api/admin/mcp-tools/{tool_id}', { ...tool(tool_id), body })),
    deleteTool: (tool_id: string) =>
      unwrap(api.DELETE('/api/admin/mcp-tools/{tool_id}', tool(tool_id))),
    approveInstructions: (
      source_id: string,
      received_sha: string,
    ): Promise<MCPSourceInstructions> =>
      unwrap(
        api.PUT('/api/admin/mcp-sources/{source_id}/instructions', {
          ...source(source_id),
          body: { received_sha },
        }),
      ),
    revokeInstructions: (source_id: string) =>
      unwrap(api.DELETE('/api/admin/mcp-sources/{source_id}/instructions', source(source_id))),
    materialize: (source_id: string, tool_id: string): Promise<MCPMaterializeResult> =>
      unwrap(
        api.POST('/api/admin/mcp-sources/{source_id}/materialize', {
          ...source(source_id),
          body: { tool_id, lister: false },
        }),
      ),
  }
}

export type McpSourceDetailApi = ReturnType<typeof mcpSourceDetailApi>
