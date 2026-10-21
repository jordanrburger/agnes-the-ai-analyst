import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  ConnectionTables,
  ConnectionTest,
  DataSourcesOverview,
  Group,
  PackageOption,
  Requirement,
  RegisterTableBody,
  RegisteredTable,
  RegistryRow,
  SecretsStatus,
  SourceConnection,
  SourceTablesListing,
} from './types'
import { semanticSourcesApi } from '../semantic-sources/api'
import type { Confirmations } from './snowflake'

function packageOption(raw: Record<string, unknown>): PackageOption | null {
  const id = typeof raw.id === 'string' ? raw.id : ''
  if (!id) return null
  return { id, name: typeof raw.name === 'string' && raw.name ? raw.name : id }
}

function createdId(raw: unknown): string {
  const id = (raw as { id?: unknown } | null)?.id
  if (typeof id !== 'string' || !id)
    throw new Error('The server did not return the new package id.')
  return id
}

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
      body: { name?: string; config?: Record<string, unknown>; enforcement_mode?: string },
      confirm: Partial<Confirmations> = {},
    ): Promise<SourceConnection> =>
      unwrap(
        api.PUT('/api/admin/source-connections/{connection_id}', {
          params: { path: { connection_id: id } },
          body: {
            ...body,
            confirm_connection_change: confirm.repoint ?? false,
            confirm_widen: confirm.widen ?? false,
          },
        }),
      ),
    createDefaultConnection: (
      source_type: string,
      name: string,
      config: Record<string, unknown>,
      confirm: Partial<Confirmations> = {},
    ): Promise<SourceConnection> =>
      unwrap(
        api.POST('/api/admin/source-connections', {
          body: {
            name,
            source_type,
            config,
            is_default: true,
            seed_from_instance_credentials: false,
            confirm_connection_change: confirm.repoint ?? false,
            confirm_widen: confirm.widen ?? false,
          },
        }),
      ),
    sourceTables: (source_type: string): Promise<SourceTablesListing> =>
      unwrap(
        api.GET('/api/admin/data-sources/{source_type}/tables', {
          params: { path: { source_type } },
        }),
      ),
    semantic: semanticSourcesApi(api),
    secrets: (): Promise<SecretsStatus> => unwrap(api.GET('/api/admin/datasource-secrets')),
    storeSecret: async (
      id: string,
      value: string,
      kind: 'storage' | 'master' | 'passphrase',
    ): Promise<void> => {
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
    register: async (body: RegisterTableBody): Promise<RegisteredTable> => {
      const result = await api.POST('/api/admin/register-table', { body })
      const kept = result.error as Partial<RegisteredTable> | undefined
      if (
        result.response.status === 500 &&
        kept?.status === 'rebuild_failed' &&
        typeof kept.id === 'string'
      )
        return kept as RegisteredTable
      return unwrap(Promise.resolve(result))
    },
    registry: async (): Promise<RegistryRow[]> =>
      (await unwrap(api.GET('/api/admin/registry'))).tables,
    sync: (tables: string[]) => unwrap(api.POST('/api/sync/trigger', { body: { tables } })),
    packages: async (): Promise<PackageOption[]> =>
      (await unwrap(api.GET('/api/admin/data-packages', { params: { query: { limit: 5000 } } })))
        .map(packageOption)
        .filter((p): p is PackageOption => p !== null)
        .sort((a, b) => a.name.localeCompare(b.name)),
    createPackage: async (name: string, slug: string): Promise<string> =>
      createdId(await unwrap(api.POST('/api/admin/data-packages', { body: { name, slug } }))),
    addTable: (pkg_id: string, table_id: string) =>
      unwrap(
        api.POST('/api/admin/data-packages/{pkg_id}/tables', {
          params: { path: { pkg_id } },
          body: { table_id },
        }),
      ),
    groups: (): Promise<Group[]> => unwrap(api.GET('/api/admin/groups')),
    createGroup: (name: string): Promise<Group> =>
      unwrap(api.POST('/api/admin/groups', { body: { name, description: null } })),
    grant: (pkg_id: string, group_id: string, requirement: Requirement) =>
      unwrap(
        api.POST('/api/admin/grants', {
          body: { group_id, resource_id: pkg_id, resource_type: 'data_package', requirement },
        }),
      ),
  }
}

export type AdminDataSourcesClient = ReturnType<typeof adminDataSourcesApi>
