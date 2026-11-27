import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type {
  CatalogEntry,
  CreateMCPSourceRequest,
  DiscoveredTool,
  GrantOutcome,
  Group,
  MCPSource,
  MCPSourceGrantResult,
  MemberAccessResult,
  MCPOAuthClient,
  MCPSourceIntrospection,
  OAuthClientConfigRequest,
  OAuthDiscoveryDetail,
  UpdateMCPSourceRequest,
} from './types'

export function toDiscoveredTools(response: MCPSourceIntrospection): DiscoveredTool[] {
  return response.tools.map((tool) => ({
    name: tool.name,
    description: tool.description || null,
    inputSchema: tool.input_schema ?? null,
    readOnly: tool.read_only === true,
  }))
}

export function toGrantOutcome(response: MCPSourceGrantResult): GrantOutcome {
  return {
    granted: response.granted,
    alreadyGranted: response.already_granted,
    total: response.total,
    adminOnly: response.admin_only,
  }
}

interface ErrorDetail {
  error?: string
  message?: string
  manual_client?: boolean
  agent_client?: boolean
  authorization_endpoint?: string
  token_endpoint?: string
  issuer?: string
  redirect_uri?: string
  scopes?: string
}

function errorDetail(error: unknown): ErrorDetail {
  if (!(error instanceof ApiError)) return {}
  const { detail } = error
  return detail !== null && typeof detail === 'object' ? (detail as ErrorDetail) : {}
}

export function isPublicUrlMissing(error: unknown): boolean {
  return errorDetail(error).error === 'public_url_not_configured'
}

const DISCOVERY_PREFIX = /^oauth_discovery_failed:\s*(\w+(?:Error|Required):\s*)?/

const API_HINT = /[;,.]?\s*\b(configure|use)\b[^;]*?\bPUT\b.*$/is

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
  const { message } = errorDetail(error)
  if (message) return message.replace(DISCOVERY_PREFIX, '').replace(API_HINT, '')
  return error instanceof Error && error.message ? error.message : fallback
}

export function oauthDiscoveryDetail(error: unknown): OAuthDiscoveryDetail | null {
  const detail = errorDetail(error)
  if (detail.manual_client !== true) return null
  return {
    message: errorMessage(error, 'The server does not support automatic client registration.'),
    authorizationEndpoint: detail.authorization_endpoint ?? '',
    tokenEndpoint: detail.token_endpoint ?? '',
    issuer: detail.issuer ?? '',
    redirectUri: detail.redirect_uri ?? '',
    scopes: detail.scopes ?? '',
    agentClient: detail.agent_client === true,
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
      const { id } = await unwrap(api.POST('/api/admin/mcp-sources', { body }))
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
    adoptExistingTool: async (source_id: string, tool: DiscoveredTool): Promise<void> => {
      const tool_id = `${source_id}__${tool.name}`
      const existing = await unwrap(
        api.GET('/api/admin/mcp-tools/{tool_id}', { params: { path: { tool_id } } }),
      )
      if (existing.source_id !== source_id) {
        throw new Error(`${tool.name} is already registered on another source`)
      }
      if (existing.original_name !== tool.name) {
        throw new Error(`${tool_id} is already registered for a different upstream tool`)
      }
      if (existing.mode !== 'passthrough') {
        throw new Error(`${tool_id} is already registered as a ${existing.mode} tool`)
      }
      const becameMutating = !tool.readOnly && !existing.mutating
      if (existing.enabled && !becameMutating) return
      await unwrap(
        api.PUT('/api/admin/mcp-tools/{tool_id}', {
          params: { path: { tool_id } },
          body: becameMutating ? { enabled: true, mutating: true } : { enabled: true },
        }),
      )
    },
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
    enable: (
      source_id: string,
      group_ids: string[],
      allow_writes: boolean,
    ): Promise<MemberAccessResult> =>
      unwrap(
        api.PUT('/api/admin/mcp-sources/{source_id}/member-access', {
          params: { path: { source_id } },
          body: { group_ids, allow_writes },
        }),
      ),
    registerOAuthClient: (source_id: string): Promise<MCPOAuthClient> =>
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
