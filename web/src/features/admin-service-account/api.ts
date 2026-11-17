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
} from './types'

export function serviceAccountHref(service_account_id: string): string {
  return `/admin/service-accounts/${encodeURIComponent(service_account_id)}`
}

function mintBody(request: MintRequest) {
  if (request.kind === 'telemetry')
    return { name: request.name, surface: 'all', scope: 'telemetry', expires_in_days: null }
  return {
    name: request.name,
    surface: 'all',
    scope: 'general',
    ...(request.expiresInDays === null ? {} : { expires_in_days: request.expiresInDays }),
    ...(request.scopes.length > 0 ? { scopes: request.scopes } : {}),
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
    mintToken: (service_account_id: string, request: MintRequest): Promise<CreatedToken> =>
      unwrap(
        api.POST('/api/admin/service-accounts/{service_account_id}/tokens', {
          ...path(service_account_id),
          body: mintBody(request),
        }),
      ),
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
