import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  AdminGroup,
  AdminUser,
  ArtifactAudience,
  CreatedToken,
  ResetPasswordResult,
  ServiceAccount,
  TokenKind,
  UsersFilter,
  UsersSummary,
} from './types'

export const PAGE_SIZE = 100

export function adminUsersApi(api: ApiClient) {
  return {
    list: ({ search, group_id }: UsersFilter): Promise<AdminUser[]> =>
      unwrap(
        api.GET('/api/users', {
          params: {
            query: {
              limit: PAGE_SIZE,
              ...(search ? { search } : {}),
              ...(group_id ? { group_id } : {}),
            },
          },
        }),
      ),
    summary: (): Promise<UsersSummary> => unwrap(api.GET('/api/users/summary')),
    groups: (): Promise<AdminGroup[]> => unwrap(api.GET('/api/admin/groups')),
    setActive: (user_id: string, active: boolean): Promise<unknown> =>
      unwrap(
        active
          ? api.POST('/api/users/{user_id}/activate', { params: { path: { user_id } } })
          : api.POST('/api/users/{user_id}/deactivate', { params: { path: { user_id } } }),
      ),
    resetPassword: (user_id: string): Promise<ResetPasswordResult> =>
      unwrap(api.POST('/api/users/{user_id}/reset-password', { params: { path: { user_id } } })),
    setPassword: (user_id: string, password: string): Promise<unknown> =>
      unwrap(
        api.POST('/api/users/{user_id}/set-password', {
          params: { path: { user_id } },
          body: { password },
        }),
      ),
    remove: (user_id: string, deleteSyncGroups = false): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/users/{user_id}', {
          params: {
            path: { user_id },
            query: deleteSyncGroups ? { delete_sync_groups: true } : undefined,
          },
        }),
      ),
    invite: (body: { email: string; name: string; send_invite: boolean }): Promise<AdminUser> =>
      unwrap(api.POST('/api/users', { body })),
    addMembership: (user_id: string, group_id: string): Promise<unknown> =>
      unwrap(
        api.POST('/api/admin/users/{user_id}/memberships', {
          params: { path: { user_id } },
          body: { group_id },
        }),
      ),
    createGroup: (name: string): Promise<AdminGroup> =>
      unwrap(api.POST('/api/admin/groups', { body: { name, description: null } })),
    serviceAccounts: (): Promise<ServiceAccount[]> =>
      unwrap(api.GET('/api/admin/service-accounts')),
    createServiceAccount: (body: { name: string; slug: string }): Promise<ServiceAccount> =>
      unwrap(api.POST('/api/admin/service-accounts', { body })),
    setServiceAccountActive: (service_account_id: string, active: boolean): Promise<unknown> =>
      unwrap(
        api.PATCH('/api/admin/service-accounts/{service_account_id}', {
          params: { path: { service_account_id } },
          body: { active },
        }),
      ),
    audience: (service_account_id: string): Promise<ArtifactAudience> =>
      unwrap(
        api.GET('/api/admin/service-accounts/{service_account_id}/artifact-audience', {
          params: { path: { service_account_id } },
        }),
      ),
    saveAudience: (service_account_id: string, group_ids: string[] | null): Promise<unknown> =>
      unwrap(
        api.PUT('/api/admin/service-accounts/{service_account_id}/artifact-audience', {
          params: { path: { service_account_id } },
          body: { group_ids },
        }),
      ),
    mintToken: (service_account_id: string, name: string, kind: TokenKind): Promise<CreatedToken> =>
      unwrap(
        api.POST('/api/admin/service-accounts/{service_account_id}/tokens', {
          params: { path: { service_account_id } },
          body: {
            name,
            surface: 'all',
            scope: kind,
            expires_in_days: kind === 'telemetry' ? null : 90,
          },
        }),
      ),
  }
}
