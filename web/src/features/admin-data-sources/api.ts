import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  ConnectionTables,
  ConnectionTest,
  DataSourcesOverview,
  RegisterTableBody,
  RegisteredTable,
  RegistryRow,
  SourceConnection,
} from './types'

export function adminDataSourcesApi(api: ApiClient) {
  return {
    overview: (): Promise<DataSourcesOverview> =>
      unwrap(api.GET('/api/admin/data-sources/overview')),
    connection: (id: string): Promise<SourceConnection> =>
      unwrap(
        api.GET('/api/admin/source-connections/{connection_id}', {
          params: { path: { connection_id: id } },
        }),
      ),
    connections: (source_type: string): Promise<SourceConnection[]> =>
      unwrap(api.GET('/api/admin/source-connections', { params: { query: { source_type } } })),
    createConnection: (name: string, stackUrl: string): Promise<SourceConnection> =>
      unwrap(
        api.POST('/api/admin/source-connections', {
          body: {
            name,
            source_type: 'keboola',
            config: { stack_url: stackUrl },
            is_default: false,
            seed_from_instance_credentials: false,
            confirm_connection_change: false,
            confirm_widen: false,
          },
        }),
      ),
    updateConnection: (
      id: string,
      body: { name?: string; config?: Record<string, unknown> },
    ): Promise<SourceConnection> =>
      unwrap(
        api.PUT('/api/admin/source-connections/{connection_id}', {
          params: { path: { connection_id: id } },
          body: { ...body, confirm_connection_change: false, confirm_widen: false },
        }),
      ),
    storeSecret: async (id: string, value: string, kind: 'storage' | 'master'): Promise<void> => {
      await unwrap(
        api.PUT('/api/admin/source-connections/{connection_id}/secret', {
          params: { path: { connection_id: id } },
          body: { value, kind },
        }),
      )
    },
    deleteConnection: async (id: string): Promise<void> => {
      await unwrap(
        api.DELETE('/api/admin/source-connections/{connection_id}', {
          params: { path: { connection_id: id } },
        }),
      )
    },
    testConnection: (id: string): Promise<ConnectionTest> =>
      unwrap(
        api.POST('/api/admin/source-connections/{connection_id}/test', {
          params: { path: { connection_id: id } },
        }),
      ),
    tables: (id: string): Promise<ConnectionTables> =>
      unwrap(
        api.GET('/api/admin/source-connections/{connection_id}/tables', {
          params: { path: { connection_id: id } },
        }),
      ),
    register: (body: RegisterTableBody): Promise<RegisteredTable> =>
      unwrap(api.POST('/api/admin/register-table', { body })),
    registry: async (): Promise<RegistryRow[]> =>
      (await unwrap(api.GET('/api/admin/registry'))).tables,
    sync: (tables: string[]) => unwrap(api.POST('/api/sync/trigger', { body: { tables } })),
  }
}

export type AdminDataSourcesClient = ReturnType<typeof adminDataSourcesApi>
