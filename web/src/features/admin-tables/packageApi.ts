import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export interface CreatedPackage {
  id: string
}

export function packageApi(api: ApiClient) {
  return {
    slugs: async (): Promise<Set<string>> => {
      const list = await unwrap(
        api.GET('/api/admin/data-packages', { params: { query: { limit: 5000 } } }),
      )
      return new Set(
        list.flatMap((p) =>
          typeof (p as Record<string, unknown>).slug === 'string'
            ? [(p as Record<string, unknown>).slug as string]
            : [],
        ),
      )
    },
    create: async (name: string, slug: string, description?: string): Promise<CreatedPackage> => {
      const created = (await unwrap(
        api.POST('/api/admin/data-packages', { body: { name, slug, description } }),
      )) as { id?: unknown }
      return { id: String(created.id) }
    },
    addTable: (pkg_id: string, table_id: string) =>
      unwrap(
        api.POST('/api/admin/data-packages/{pkg_id}/tables', {
          params: { path: { pkg_id } },
          body: { table_id },
        }),
      ),
  }
}

export type PackageClient = ReturnType<typeof packageApi>
