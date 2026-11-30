import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { AdminUser } from '../admin-users/types'
import { listAllAdminTokens } from '../tokens/api'
import type {
  DailyBudget,
  EffectiveAccess,
  LibraryPreview,
  Membership,
  UserActivity,
  UserSessions,
  UserShares,
  UserToken,
} from './types'

export const LOG_PAGE_SIZE = 50

export function adminUserDetailApi(api: ApiClient) {
  const path = (user_id: string) => ({ params: { path: { user_id } } })
  return {
    get: (user_id: string): Promise<AdminUser> =>
      unwrap(api.GET('/api/users/{user_id}', path(user_id))),
    rename: (user_id: string, name: string): Promise<AdminUser> =>
      unwrap(api.PATCH('/api/users/{user_id}', { ...path(user_id), body: { name } })),
    memberships: (user_id: string): Promise<Membership[]> =>
      unwrap(api.GET('/api/admin/users/{user_id}/memberships', path(user_id))),
    addMembership: (user_id: string, group_id: string, confirmOwned = false): Promise<unknown> =>
      unwrap(
        api.POST('/api/admin/users/{user_id}/memberships', {
          params: { path: { user_id }, query: confirmOwned ? { confirm_owned: true } : undefined },
          body: { group_id },
        }),
      ),
    removeMembership: (user_id: string, group_id: string, confirmOwned = false): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/admin/users/{user_id}/memberships/{group_id}', {
          params: {
            path: { user_id, group_id },
            query: confirmOwned ? { confirm_owned: true } : undefined,
          },
        }),
      ),
    effectiveAccess: (user_id: string): Promise<EffectiveAccess> =>
      unwrap(api.GET('/api/admin/users/{user_id}/effective-access', path(user_id))),
    libraryPreview: (user_id: string): Promise<LibraryPreview> =>
      unwrap(api.GET('/api/admin/users/{user_id}/library-preview', path(user_id))),
    allPackages: async (): Promise<{ id: string; name: string }[]> => {
      const overview = await unwrap(api.GET('/api/admin/access-overview'))
      const packages = overview.resources.find((r) => r.type_key === 'data_package')
      return (packages?.blocks ?? []).flatMap((block) =>
        (Array.isArray(block.items) ? (block.items as Record<string, unknown>[]) : []).map(
          (item) => ({
            id: String(item.resource_id ?? ''),
            name: String(item.name ?? item.resource_id ?? ''),
          }),
        ),
      )
    },
    viewAs: (user_id: string, return_to: string): Promise<{ redirect: string }> =>
      unwrap(api.POST('/api/admin/view-as', { body: { user_id, next: '/library', return_to } })),
    shares: (user_id: string): Promise<UserShares> =>
      unwrap(api.GET('/api/admin/users/{user_id}/shares', path(user_id))),
    tokens: async (user_id: string): Promise<UserToken[]> => {
      const owned = await listAllAdminTokens(api, user_id)
      return owned.filter((token) => token.user_id === user_id)
    },
    revokeToken: (token_id: string): Promise<unknown> =>
      unwrap(api.DELETE('/auth/admin/tokens/{token_id}', { params: { path: { token_id } } })),
    sessions: (user_id: string, offset: number): Promise<UserSessions> =>
      unwrap(
        api.GET('/api/admin/users/{user_id}/sessions', {
          params: { path: { user_id }, query: { limit: LOG_PAGE_SIZE, offset } },
        }),
      ),
    dailyBudget: (user_id: string): Promise<DailyBudget> =>
      unwrap(api.GET('/api/admin/users/{user_id}/daily-budget', path(user_id))),
    setTopup: (
      user_id: string,
      day: string | undefined,
      amount_usd: number,
      reason: string | null,
    ): Promise<DailyBudget> =>
      unwrap(
        api.PUT('/api/admin/users/{user_id}/daily-budget', {
          ...path(user_id),
          body: { amount_usd, reason, day },
        }),
      ),
    clearTopup: (user_id: string, day: string | undefined): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/admin/users/{user_id}/daily-budget', {
          params: { path: { user_id }, query: { day } },
        }),
      ),
    activity: (user_id: string, offset: number): Promise<UserActivity> =>
      unwrap(
        api.GET('/api/admin/users/{user_id}/activity', {
          params: { path: { user_id }, query: { limit: LOG_PAGE_SIZE, offset } },
        }),
      ),
  }
}
