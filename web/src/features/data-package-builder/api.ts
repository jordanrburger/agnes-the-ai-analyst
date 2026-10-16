import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import type { BuilderTurnReply, BuilderTurnRequest } from '../../patterns'
import type { PackagePatch, Requirement, TurnDraft } from './draft'

export type RegistryTable = components['schemas']['TableRegistryRow']
export type Group = components['schemas']['GroupResponse']
export type Grant = components['schemas']['GrantResponse']

export interface StoredPackage {
  id: string
  slug: string
  name: string
  description?: string | null
  status?: string | null
  category?: string | null
  example_questions?: string[] | null
  tables?: { id: string; name: string }[]
}

export interface PackageFields {
  name: string
  slug: string
  description: string
  status: string
  category: string
  example_questions: string[]
}

const RESOURCE_TYPE = 'data_package'

export function dataPackageBuilderApi(api: ApiClient) {
  return {
    turn: (
      request: BuilderTurnRequest<TurnDraft>,
      signal: AbortSignal,
    ): Promise<BuilderTurnReply<PackagePatch>> =>
      unwrap(
        api.POST('/api/admin/data-packages/builder/turn', { body: request, signal }),
      ) as Promise<BuilderTurnReply<PackagePatch>>,
    tables: async (): Promise<RegistryTable[]> => {
      const body = await unwrap(api.GET('/api/admin/registry'))
      return body?.tables ?? []
    },
    groups: (): Promise<Group[]> => unwrap(api.GET('/api/admin/groups')),
    get: (pkg_id: string): Promise<StoredPackage> =>
      unwrap(
        api.GET('/api/admin/data-packages/{pkg_id}', { params: { path: { pkg_id } } }),
      ) as Promise<StoredPackage>,
    grants: async (pkg_id: string): Promise<Grant[]> => {
      const rows = await unwrap(
        api.GET('/api/admin/grants', { params: { query: { resource_type: RESOURCE_TYPE } } }),
      )
      return rows.filter((grant) => grant.resource_id === pkg_id)
    },
    create: (fields: PackageFields): Promise<StoredPackage> =>
      unwrap(
        api.POST('/api/admin/data-packages', {
          body: { ...fields, category: fields.category || null },
        }),
      ) as Promise<StoredPackage>,
    update: (pkg_id: string, fields: Omit<PackageFields, 'slug'>) =>
      unwrap(
        api.PUT('/api/admin/data-packages/{pkg_id}', {
          params: { path: { pkg_id } },
          body: fields,
        }),
      ),
    addTable: (pkg_id: string, table_id: string) =>
      unwrap(
        api.POST('/api/admin/data-packages/{pkg_id}/tables', {
          params: { path: { pkg_id } },
          body: { table_id },
        }),
      ),
    removeTable: (pkg_id: string, table_id: string) =>
      unwrap(
        api.DELETE('/api/admin/data-packages/{pkg_id}/tables/{table_id}', {
          params: { path: { pkg_id, table_id } },
        }),
      ),
    grant: (pkg_id: string, group_id: string, requirement: Requirement) =>
      unwrap(
        api.POST('/api/admin/grants', {
          body: { group_id, resource_id: pkg_id, resource_type: RESOURCE_TYPE, requirement },
        }),
      ),
    changeGrant: (grant_id: string, requirement: Requirement) =>
      unwrap(
        api.PUT('/api/admin/grants/{grant_id}', {
          params: { path: { grant_id } },
          body: { requirement },
        }),
      ),
    revokeGrant: (grant_id: string) =>
      unwrap(api.DELETE('/api/admin/grants/{grant_id}', { params: { path: { grant_id } } })),
  }
}

export type DataPackageBuilderApi = ReturnType<typeof dataPackageBuilderApi>
