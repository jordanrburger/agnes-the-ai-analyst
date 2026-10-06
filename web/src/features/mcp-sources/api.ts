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

const DISCOVERY_PREFIX = /^oauth_discovery_failed:\s*(OAuthDiscoveryError:\s*)?/

const API_HINT = /[;,]?\s*(configure|use)\s+PUT\s+\S+/i

const STATUS_REASONS: [RegExp, string][] = [
  [/\b401\b|unauthori[sz]ed/i, 'the server rejected the credentials (401 Unauthorized)'],
  [/\b403\b|forbidden/i, 'the server refused access (403 Forbidden)'],
  [/\b404\b|not found/i, 'the server has nothing at that address (404 Not Found)'],
]

export function connectionReason(raw: string): string {
  for (const [pattern, reason] of STATUS_REASONS) {
    if (pattern.test(raw)) return reason
  }
  return raw.replace(/^introspect_failed:\s*/, '')
}

export function errorMessage(error: unknown, fallback: string): string {
  if (error instanceof ApiError) {
    const detail = asRecord(error.detail)
    const message = asString(detail.message)
    if (message) return message.replace(DISCOVERY_PREFIX, '').replace(API_HINT, '')
  }
  return error instanceof Error && error.message ? error.message : fallback
}

export function oauthDiscoveryDetail(error: unknown): OAuthDiscoveryDetail | null {
  if (!(error instanceof ApiError)) return null
  const detail = asRecord(error.detail)
  const raw = asString(detail.message) || error.message
  if (!raw.includes('oauth/client')) return null
  return {
    message: errorMessage(error, raw),
    authorizationEndpoint: asString(detail.authorization_endpoint),
    tokenEndpoint: asString(detail.token_endpoint),
    issuer: asString(detail.issuer),
    redirectUri: asString(detail.redirect_uri),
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
      const id = asString(created.id)
      if (!id) throw new Error('The server created the source but did not return its id.')
      return id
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
