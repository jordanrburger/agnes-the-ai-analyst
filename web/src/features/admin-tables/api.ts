import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { PackageOption, RegistryRow, TablesOverview } from './types'

function packageOption(raw: Record<string, unknown>): PackageOption | null {
  const id = typeof raw.id === 'string' ? raw.id : ''
  if (!id) return null
  const name = typeof raw.name === 'string' && raw.name ? raw.name : id
  return { id, name }
}

export function adminTablesApi(api: ApiClient) {
  return {
    registry: async (): Promise<RegistryRow[]> =>
      (await unwrap(api.GET('/api/admin/registry'))).tables,
    overview: (): Promise<TablesOverview> => unwrap(api.GET('/api/admin/tables/overview')),
    packages: async (): Promise<PackageOption[]> =>
      (await unwrap(api.GET('/api/admin/data-packages', { params: { query: { limit: 5000 } } })))
        .map(packageOption)
        .filter((p): p is PackageOption => p !== null)
        .sort((a, b) => a.name.localeCompare(b.name)),
    sync: (tables: string[]) => unwrap(api.POST('/api/sync/trigger', { body: { tables } })),
    addToPackage: (pkg_id: string, table_id: string) =>
      unwrap(
        api.POST('/api/admin/data-packages/{pkg_id}/tables', {
          params: { path: { pkg_id } },
          body: { table_id },
        }),
      ),
    unregister: (table_id: string, confirm_widen = false) =>
      unwrap(
        api.DELETE('/api/admin/registry/{table_id}', {
          params: { path: { table_id }, query: confirm_widen ? { confirm_widen } : {} },
        }),
      ),
    refreshOnChange: (table_id: string) =>
      unwrap(
        api.PUT('/api/admin/registry/{table_id}', {
          params: { path: { table_id } },
          body: { sync_schedule: 'on_change', confirm_widen: false },
        }),
      ),
  }
}

export type AdminTablesClient = ReturnType<typeof adminTablesApi>
