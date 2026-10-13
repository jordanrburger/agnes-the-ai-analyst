import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { AdminUser } from '../admin-users/types'
import type {
  EffectiveAccess,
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
    addMembership: (user_id: string, group_id: string): Promise<unknown> =>
      unwrap(
        api.POST('/api/admin/users/{user_id}/memberships', {
          ...path(user_id),
          body: { group_id },
        }),
      ),
    removeMembership: (user_id: string, group_id: string): Promise<unknown> =>
      unwrap(
        api.DELETE('/api/admin/users/{user_id}/memberships/{group_id}', {
          params: { path: { user_id, group_id } },
        }),
      ),
    effectiveAccess: (user_id: string): Promise<EffectiveAccess> =>
      unwrap(api.GET('/api/admin/users/{user_id}/effective-access', path(user_id))),
    shares: (user_id: string): Promise<UserShares> =>
      unwrap(api.GET('/api/admin/users/{user_id}/shares', path(user_id))),
    tokens: async (user_id: string): Promise<UserToken[]> => {
      const all = await unwrap(api.GET('/auth/admin/tokens'))
      return all.filter((token) => token.user_id === user_id)
    },
    revokeToken: (token_id: string): Promise<unknown> =>
      unwrap(api.DELETE('/auth/admin/tokens/{token_id}', { params: { path: { token_id } } })),
    sessions: (user_id: string, offset: number): Promise<UserSessions> =>
      unwrap(
        api.GET('/api/admin/users/{user_id}/sessions', {
          params: { path: { user_id }, query: { limit: LOG_PAGE_SIZE, offset } },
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
