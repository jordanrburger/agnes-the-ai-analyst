import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { GrantTier } from '../../patterns'

export type AccessOverview = components['schemas']['AccessOverviewResponse']
export type OverviewGroup = components['schemas']['AccessOverviewGroup']
export type OverviewGrant = components['schemas']['AccessOverviewGrant']
export type OverviewResource = components['schemas']['AccessOverviewResource']
export type GrantBatchItem = components['schemas']['GrantBatchItem']

export const OVERVIEW_KEY = ['admin-access-overview'] as const

export function accessApi(api: ApiClient) {
  return {
    overview: (): Promise<AccessOverview> => unwrap(api.GET('/api/admin/access-overview')),
    people: async (): Promise<Map<string, string>> => {
      const users = await unwrap(api.GET('/api/users', { params: { query: { limit: 1000 } } }))
      return new Map(
        users
          .filter((u) => u.email && u.name)
          .map((u) => [u.email.toLowerCase(), u.name as string] as const),
      )
    },
    changeTier: (grant_id: string, requirement: GrantTier) =>
      unwrap(
        api.PUT('/api/admin/grants/{grant_id}', {
          params: { path: { grant_id } },
          body: { requirement },
        }),
      ),
    revoke: (grant_id: string) =>
      unwrap(api.DELETE('/api/admin/grants/{grant_id}', { params: { path: { grant_id } } })),
    batch: (items: GrantBatchItem[]) =>
      unwrap(api.POST('/api/admin/grants:batch', { body: { items } })),
    searchResources: async (resource_type: string, q: string) =>
      (await unwrap(
        api.GET('/api/admin/access/resources/{resource_type}/search', {
          params: { path: { resource_type }, query: { q, limit: 50 } },
        }),
      )) as Record<string, unknown>[],
  }
}

export type AccessApi = ReturnType<typeof accessApi>
