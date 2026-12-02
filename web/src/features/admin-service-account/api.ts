import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { CreatedToken, ServiceAccount } from '../admin-users/types'
import type {
  AccountChange,
  AccountBoundApp,
  MintRequest,
  NewServiceAccount,
  PolicyTableAllowance,
  ServiceAccountDetail,
  SiteRegistrarConnection,
} from './types'
import { DIRECTORY_IMPORT_SCOPE_PREFIX, SHAREPOINT_SITES_SCOPE } from './types'

export function serviceAccountHref(service_account_id: string): string {
  return `/admin/service-accounts/${encodeURIComponent(service_account_id)}`
}

function registrarIds(config: unknown): string[] {
  const parsed: unknown = typeof config === 'string' ? safeJson(config) : config
  if (!parsed || typeof parsed !== 'object') return []
  const registration = (parsed as Record<string, unknown>).site_registration
  if (!registration || typeof registration !== 'object') return []
  const ids = (registration as Record<string, unknown>).service_account_ids
  return Array.isArray(ids) ? ids.filter((id): id is string => typeof id === 'string') : []
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text)
  } catch {
    return null
  }
}

function mintBody(request: Exclude<MintRequest, { kind: 'sharepoint_sites' }>) {
  if (request.kind === 'telemetry')
    return { name: request.name, surface: 'all', scope: 'telemetry', expires_in_days: null }
  const scopes =
    request.kind === 'directory_import'
      ? [`${DIRECTORY_IMPORT_SCOPE_PREFIX}${request.source}`]
      : request.scopes
  return {
    name: request.name,
    surface: 'all',
    scope: 'general',
    ...(request.expiresInDays === null ? {} : { expires_in_days: request.expiresInDays }),
    ...(scopes.length > 0 ? { scopes } : {}),
  }
}

export function serviceAccountApi(api: ApiClient) {
  const path = (service_account_id: string) => ({ params: { path: { service_account_id } } })
  return {
    get: (service_account_id: string): Promise<ServiceAccountDetail> =>
      unwrap(api.GET('/api/admin/service-accounts/{service_account_id}', path(service_account_id))),
    create: (body: NewServiceAccount): Promise<ServiceAccount> =>
      unwrap(api.POST('/api/admin/service-accounts', { body })),
    update: (service_account_id: string, body: AccountChange): Promise<unknown> =>
      unwrap(
        api.PATCH('/api/admin/service-accounts/{service_account_id}', {
          ...path(service_account_id),
          body,
        }),
      ),
    mintToken: async (service_account_id: string, request: MintRequest): Promise<CreatedToken> => {
      if (request.kind === 'sharepoint_sites') {
        const minted = await unwrap(
          api.POST('/api/admin/sharepoint/connections/{connection_id}/site-registration/tokens', {
            params: { path: { connection_id: request.connectionId } },
            body: {
              service_account_id,
              ...(request.expiresInDays === null ? {} : { expires_in_days: request.expiresInDays }),
            },
          }),
        )
        return {
          id: minted.id,
          name: '',
          prefix: minted.prefix,
          token: minted.token,
          expires_at: minted.expires_at ?? null,
          created_at: '',
          scopes: [`${SHAREPOINT_SITES_SCOPE}:${request.connectionId}`],
        }
      }
      return unwrap(
        api.POST('/api/admin/service-accounts/{service_account_id}/tokens', {
          ...path(service_account_id),
          body: mintBody(request),
        }),
      )
    },
    directorySources: async (): Promise<string[]> => {
      const list = await unwrap(api.GET('/api/admin/directory/sources'))
      return list.sources.filter((row) => row.kind === 'import').map((row) => row.source)
    },
    siteRegistrarConnections: async (
      service_account_id: string,
    ): Promise<SiteRegistrarConnection[]> => {
      const connections = await unwrap(
        api.GET('/api/admin/source-connections', {
          params: { query: { source_type: 'sharepoint' } },
        }),
      )
      return connections
        .filter((connection) => registrarIds(connection.config).includes(service_account_id))
        .map((connection) => ({ id: connection.id, name: connection.name }))
    },
    boundApps: (service_account_id: string): Promise<AccountBoundApp[]> =>
      unwrap(
        api.GET(
          '/api/admin/service-accounts/{service_account_id}/bound-apps',
          path(service_account_id),
        ),
      ),
    policyTables: async (service_account_id: string): Promise<PolicyTableAllowance[]> =>
      (
        await unwrap(
          api.GET(
            '/api/admin/service-accounts/{service_account_id}/policy-tables',
            path(service_account_id),
          ),
        )
      ).data,
    allowPolicyTable: (
      service_account_id: string,
      table_id: string,
    ): Promise<PolicyTableAllowance> =>
      unwrap(
        api.PUT('/api/admin/service-accounts/{service_account_id}/policy-tables/{table_id}', {
          params: { path: { service_account_id, table_id } },
        }),
      ),
    removePolicyTable: (service_account_id: string, table_id: string): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/admin/service-accounts/{service_account_id}/policy-tables/{table_id}', {
          params: { path: { service_account_id, table_id } },
        }),
      ),
    revokeToken: (token_id: string): Promise<unknown> =>
      unwrap(api.DELETE('/auth/admin/tokens/{token_id}', { params: { path: { token_id } } })),
  }
}
