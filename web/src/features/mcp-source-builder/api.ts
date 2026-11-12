import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { BuilderTurnRequest } from '../../patterns'
import { connectionReason, errorMessage, mcpSourcesApi } from '../mcp-sources/api'
import type { BuilderTool, McpDraft, McpTurnResponse, PreviewIntrospectRequest } from './draft'

export function mcpSourceBuilderApi(api: ApiClient) {
  const sources = mcpSourcesApi(api)
  return {
    ...sources,
    turn: (request: BuilderTurnRequest<McpDraft>, signal: AbortSignal): Promise<McpTurnResponse> =>
      unwrap(api.POST('/api/admin/mcp-sources/builder/turn', { body: request, signal })),
    previewIntrospect: async (body: PreviewIntrospectRequest): Promise<BuilderTool[]> => {
      const { tools } = await unwrap(
        api.POST('/api/admin/mcp-sources/preview-introspect', { body }),
      )
      return tools.map((tool) => ({
        name: tool.name,
        description: tool.description || null,
        inputSchema: tool.input_schema ?? null,
        readOnly: tool.read_only ?? null,
        enabled: tool.read_only === true,
      }))
    },
    source: (source_id: string) =>
      unwrap(api.GET('/api/admin/mcp-sources/{source_id}', { params: { path: { source_id } } })),
    memberAccess: (source_id: string) =>
      unwrap(
        api.GET('/api/admin/mcp-sources/{source_id}/member-access', {
          params: { path: { source_id } },
        }),
      ),
    setMemberAccess: (source_id: string, group_ids: string[], allow_writes = false) =>
      unwrap(
        api.PUT('/api/admin/mcp-sources/{source_id}/member-access', {
          params: { path: { source_id } },
          body: { group_ids, allow_writes },
        }),
      ),
    setToolEnabled: async (tool_id: string, enabled: boolean): Promise<void> => {
      try {
        await unwrap(
          api.PUT('/api/admin/mcp-tools/{tool_id}', {
            params: { path: { tool_id } },
            body: { enabled },
          }),
        )
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 404)) throw error
      }
    },
    revokeGroup: async (source_id: string, group_id: string): Promise<void> => {
      try {
        await unwrap(
          api.DELETE('/api/admin/mcp-sources/{source_id}/grants/{group_id}', {
            params: { path: { source_id, group_id } },
          }),
        )
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 404)) throw error
      }
    },
    clearMemberAccess: (source_id: string) =>
      unwrap(
        api.DELETE('/api/admin/mcp-sources/{source_id}/member-access', {
          params: { path: { source_id } },
        }),
      ),
    registerTool: async (source_id: string, tool: BuilderTool): Promise<void> => {
      try {
        await sources.registerTool(source_id, {
          name: tool.name,
          description: tool.description,
          inputSchema: tool.inputSchema,
          readOnly: tool.readOnly === true,
        })
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 409)) throw error
      }
    },
    grantGroup: async (source_id: string, group_id: string): Promise<void> => {
      try {
        await sources.grant(source_id, group_id)
      } catch (error) {
        if (!(error instanceof ApiError && error.status === 409)) throw error
        const detail = error.detail as { error?: string } | null
        if (detail?.error === 'no_tools_registered') throw error
      }
    },
  }
}

export type McpSourceBuilderApi = ReturnType<typeof mcpSourceBuilderApi>

export function connectionError(error: unknown): string {
  const raw = errorMessage(error, '')
  if (/\b401\b|unauthori[sz]ed/i.test(raw))
    return 'The server rejected the credentials (401 Unauthorized).'
  if (/\b403\b|forbidden/i.test(raw)) return 'The server refused access (403 Forbidden).'
  if (/\b404\b|not found/i.test(raw)) {
    return 'The server has nothing at that address (404 Not Found). Check the URL.'
  }
  if (/nodename|name or service not known|getaddrinfo|name resolution|resolve/i.test(raw)) {
    return 'That host name does not resolve. Check the URL for typos.'
  }
  if (/connect|timed? ?out|timeout|refused/i.test(raw)) {
    return 'Could not reach the server. Check the URL and that the server is running.'
  }
  const reason = raw ? connectionReason(raw) : ''
  return reason ? `Could not reach the server: ${reason}` : 'Could not reach the server.'
}
