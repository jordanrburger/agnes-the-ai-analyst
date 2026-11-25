import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type PackageAccessRequest = components['schemas']['PackageAccessRequestState']

export type PackageAccessCreated = components['schemas']['PackageAccessRequestCreated']

export type PackageAccessCard = components['schemas']['PackageAccessCard']

export interface RestrictedTable {
  id: string
  name: string
  state: 'no_access' | 'partial' | 'passthrough'
}

export const REASON_MAX = 500

export const tablesParam = (ids: readonly string[]) => [...new Set(ids)].sort().join(',')

export const packageAccessCardKey = (slug: string, tables: string) =>
  ['package-access-card', slug, tables] as const

export function packageAccessApi(api: ApiClient) {
  return {
    create: (slug: string, tables: string[], reason: string): Promise<PackageAccessCreated> =>
      unwrap(
        api.POST('/api/data-packages/{slug}/access-requests', {
          params: { path: { slug } },
          body: { tables, reason: reason.trim() || null },
        }),
      ),
    card: (slug: string, tables: string): Promise<PackageAccessCard> =>
      unwrap(
        api.GET('/api/v1/package-access/card', { params: { query: { package: slug, tables } } }),
      ),
  }
}

export type PackageAccessClient = ReturnType<typeof packageAccessApi>
