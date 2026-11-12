import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { adminTablesApi } from './api'

export type SourceConnection = components['schemas']['SourceConnection']

export interface TreeTable {
  name: string
  tableType: string | null
}

export interface TreeSchema {
  name: string
  tables: TreeTable[]
}

function record(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : {}
}

function list(value: unknown): unknown[] {
  return Array.isArray(value) ? (value as unknown[]) : []
}

function str(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

export function parseSchemas(raw: unknown): TreeSchema[] {
  return list(record(raw).schemas).flatMap((s) => {
    const schema = record(s)
    const name = str(schema.name)
    if (!name) return []
    const tables = list(schema.tables).flatMap((t) => {
      const table = record(t)
      const tableName = str(table.name)
      return tableName ? [{ name: tableName, tableType: str(table.table_type) || null }] : []
    })
    return [{ name, tables }]
  })
}

function bigqueryOnly<T extends { source?: string | null }>(body: T): T {
  if (body.source && body.source !== 'bigquery')
    throw new Error(
      `Discovery browses this instance's own data source, which is ${body.source}, not BigQuery.`,
    )
  return body
}

export function registerApi(api: ApiClient) {
  return {
    connectedSources: async (): Promise<string[]> =>
      (await unwrap(api.GET('/api/admin/data-sources/overview'))).sources
        .filter((s) => !s.derived)
        .map((s) => s.source_type),
    connections: (source_type: string): Promise<SourceConnection[]> =>
      unwrap(api.GET('/api/admin/source-connections', { params: { query: { source_type } } })),
    bigqueryDatasets: async (): Promise<string[]> =>
      (bigqueryOnly(await unwrap(api.GET('/api/admin/discover-tables'))).datasets ?? []).map(
        (d) => d.dataset_id,
      ),
    bigqueryTables: async (dataset: string): Promise<TreeTable[]> =>
      (
        bigqueryOnly(
          await unwrap(api.GET('/api/admin/discover-tables', { params: { query: { dataset } } })),
        ).tables ?? []
      ).flatMap((t) => {
        const id = str(t.table_id)
        return id ? [{ name: id, tableType: str(t.table_type) || null }] : []
      }),
    snowflakeSchemas: async (): Promise<TreeSchema[]> =>
      parseSchemas(
        await unwrap(
          api.GET('/api/admin/data-sources/{source_type}/tables', {
            params: { path: { source_type: 'snowflake' } },
          }),
        ),
      ),
  }
}

export type RegisterClient = ReturnType<typeof adminTablesApi> & ReturnType<typeof registerApi>

export function registerClient(api: ApiClient): RegisterClient {
  return { ...adminTablesApi(api), ...registerApi(api) }
}
