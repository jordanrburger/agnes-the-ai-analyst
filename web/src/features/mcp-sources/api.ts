import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type {
  CatalogEntry,
  CreateMCPSourceRequest,
  DiscoveredTool,
  GrantOutcome,
  Group,
  MCPSource,
  OAuthClientConfigRequest,
  OAuthDiscoveryDetail,
  UpdateMCPSourceRequest,
} from './types'

const asRecord = (value: unknown): Record<string, unknown> =>
  value !== null && typeof value === 'object' ? (value as Record<string, unknown>) : {}

const asString = (value: unknown): string => (typeof value === 'string' ? value : '')

const asNumber = (value: unknown): number => (typeof value === 'number' ? value : 0)

export function toDiscoveredTools(response: unknown): DiscoveredTool[] {
  const tools = asRecord(response).tools
  if (!Array.isArray(tools)) return []
  return tools.flatMap((item) => {
    const tool = asRecord(item)
    const name = asString(tool.name)
    if (!name) return []
    const schema = tool.input_schema
    return [
      {
        name,
        description: asString(tool.description) || null,
        inputSchema: schema !== null && typeof schema === 'object' ? asRecord(schema) : null,
        readOnly: tool.read_only === true,
      },
    ]
  })
}

export function toGrantOutcome(response: unknown): GrantOutcome {
  const body = asRecord(response)
  return {
    granted: asNumber(body.granted),
    alreadyGranted: asNumber(body.already_granted),
    total: asNumber(body.total),
    adminOnly: asNumber(body.admin_only),
  }
}

export function oauthDiscoveryDetail(error: unknown): OAuthDiscoveryDetail | null {
  if (!(error instanceof ApiError)) return null
  const detail = asRecord(error.detail)
  const message = asString(detail.message) || error.message
  if (!message.includes('oauth/client')) return null
  return {
    message: message.replace(/^oauth_discovery_failed:\s*/, ''),
    authorizationEndpoint: asString(detail.authorization_endpoint),
    tokenEndpoint: asString(detail.token_endpoint),
    issuer: asString(detail.issuer),
  }
}

export function mcpSourcesApi(api: ApiClient) {
  return {
    list: (): Promise<MCPSource[]> => unwrap(api.GET('/api/admin/mcp-sources')),
    update: (source_id: string, body: UpdateMCPSourceRequest): Promise<MCPSource> =>
      unwrap(
        api.PUT('/api/admin/mcp-sources/{source_id}', {
          params: { path: { source_id } },
          body,
        }),
      ),
    remove: (source_id: string) =>
      unwrap(api.DELETE('/api/admin/mcp-sources/{source_id}', { params: { path: { source_id } } })),
    catalog: async (): Promise<CatalogEntry[]> =>
      (await unwrap(api.GET('/api/admin/mcp-catalog'))).entries,
    create: async (body: CreateMCPSourceRequest): Promise<string> => {
      const created = asRecord(await unwrap(api.POST('/api/admin/mcp-sources', { body })))
      return asString(created.id)
    },
    setSecret: (source_id: string, value: string) =>
      unwrap(
        api.PUT('/api/admin/mcp-sources/{source_id}/secret', {
          params: { path: { source_id } },
          body: { value },
        }),
      ),
    introspect: async (source_id: string): Promise<DiscoveredTool[]> =>
      toDiscoveredTools(
        await unwrap(
          api.POST('/api/admin/mcp-sources/{source_id}/introspect', {
            params: { path: { source_id } },
          }),
        ),
      ),
    registerTool: (source_id: string, tool: DiscoveredTool) =>
      unwrap(
        api.POST('/api/admin/mcp-tools', {
          body: {
            tool_id: `${source_id}__${tool.name}`,
            source_id,
            original_name: tool.name,
            exposed_name: tool.name,
            mode: 'passthrough',
            description: tool.description,
            input_schema: tool.inputSchema,
            mutating: !tool.readOnly,
            enabled: true,
          },
        }),
      ),
    groups: (): Promise<Group[]> => unwrap(api.GET('/api/admin/groups')),
    grant: async (source_id: string, group_id: string): Promise<GrantOutcome> =>
      toGrantOutcome(
        await unwrap(
          api.POST('/api/admin/mcp-sources/{source_id}/grants', {
            params: { path: { source_id } },
            body: { group_id },
          }),
        ),
      ),
    registerOAuthClient: (source_id: string) =>
      unwrap(
        api.POST('/api/admin/mcp-sources/{source_id}/oauth/register', {
          params: { path: { source_id } },
        }),
      ),
    setOAuthClient: (source_id: string, body: OAuthClientConfigRequest) =>
      unwrap(
        api.PUT('/api/admin/mcp-sources/{source_id}/oauth/client', {
          params: { path: { source_id } },
          body,
        }),
      ),
  }
}

export type McpSourcesApi = ReturnType<typeof mcpSourcesApi>
