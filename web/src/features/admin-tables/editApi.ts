import type { ApiClient } from '../../api/client'
import { registerApi } from './registerApi'
import { ApiError, rawDetail, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { currentBrand } from '../../brand'
import type { TablePackage } from './editForm'
import { pluralize } from '../../patterns/pluralize'

type Schemas = components['schemas']

export type EditPayload = Omit<Schemas['UpdateTableRequest'], 'confirm_widen'>

export interface WidenRefusal {
  tables: string[]
  hint?: string
}

export interface EditContext {
  packages: TablePackage[]
  connectedSources: string[]
  retirementEnabled: boolean
}

export interface ConnectionTest {
  ok: boolean
  message: string
}

export function widenRefusal(error: unknown): WidenRefusal | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const detail = error.detail as { reason?: unknown; tables?: unknown; hint?: unknown } | undefined
  if (!detail || detail.reason !== 'enforcement_mode_would_widen') return null
  return {
    tables: Array.isArray(detail.tables) ? detail.tables.map(String) : [],
    hint: typeof detail.hint === 'string' ? detail.hint : undefined,
  }
}

const refusalTexts = (brandName: string): Record<string, string> => ({
  passthrough_blocked_by_materialized:
    'Passthrough cannot apply while these BigQuery tables are materialized (a saved server-side copy).',
  passthrough_blocked_by_ducklake_file_catalog:
    'Passthrough is not available while the DuckLake analytics catalog is a DuckDB file.',
  local_copy_forbidden: `This BigQuery table reads as each person, so ${brandName} cannot keep a synced copy of it.`,
  enforcement_change_in_progress: 'Another change to BigQuery access is being saved right now.',
})

export function updateErrorText(error: unknown): string {
  if (error instanceof ApiError) {
    const detail = error.detail as
      | { reason?: unknown; tables?: unknown; hint?: unknown }
      | undefined
    const text =
      typeof detail?.reason === 'string'
        ? refusalTexts(currentBrand().full)[detail.reason]
        : undefined
    if (text) {
      const tables: unknown[] = Array.isArray(detail?.tables) ? detail.tables : []
      return [
        text,
        tables.length > 0 ? `Tables: ${tables.join(', ')}.` : '',
        typeof detail?.hint === 'string' ? detail.hint : '',
      ]
        .filter(Boolean)
        .join(' ')
    }
  }
  return error instanceof Error ? error.message : 'Update failed.'
}

function testText(body: unknown, ok: boolean): string {
  const data = (body ?? {}) as Record<string, unknown>
  if (ok && typeof data.bucket_count === 'number')
    return `${pluralize(data.bucket_count, 'bucket')} visible (${String(data.elapsed_ms)} ms)`
  if (ok)
    return typeof data.project_name === 'string'
      ? `Connected to ${data.project_name}.`
      : 'Connected.'
  const error = data.error ?? data.detail
  return typeof error === 'string' && error ? error : 'The connection test failed.'
}

export function discoveryFailure(error: unknown): unknown {
  const detail = rawDetail(error)
  const reason =
    detail && typeof detail === 'object' && 'error' in detail ? detail.error : undefined
  return typeof reason === 'string' && reason.trim()
    ? new Error(reason.split(' [{')[0]?.trim() ?? reason)
    : error
}

function explained<A extends unknown[], R>(call: (...args: A) => Promise<R>) {
  return async (...args: A): Promise<R> => {
    try {
      return await call(...args)
    } catch (error) {
      throw discoveryFailure(error)
    }
  }
}

export function editApi(api: ApiClient) {
  const discovery = registerApi(api)
  return {
    bigqueryDatasets: explained(discovery.bigqueryDatasets),
    bigqueryTables: explained(discovery.bigqueryTables),
    connections: discovery.connections,
    update: (table_id: string, payload: EditPayload, confirm_widen = false) =>
      unwrap(
        api.PUT('/api/admin/registry/{table_id}', {
          params: { path: { table_id } },
          body: { confirm_widen, ...payload },
        }),
      ),
    context: async (table_id: string): Promise<EditContext> => {
      const overview = await unwrap(api.GET('/api/admin/tables/overview'))
      return {
        packages: (overview.delivery[table_id]?.packages ?? []).map((p) => ({
          id: p.id,
          name: p.name || p.id,
        })),
        connectedSources: overview.connected_sources,
        retirementEnabled: overview.table_retirement_enabled === true,
      }
    },
    removeFromPackage: (pkg_id: string, table_id: string) =>
      unwrap(
        api.DELETE('/api/admin/data-packages/{pkg_id}/tables/{table_id}', {
          params: { path: { pkg_id, table_id } },
        }),
      ),
    testKeboola: async (connection_id: string | null | undefined): Promise<ConnectionTest> => {
      try {
        if (connection_id) {
          const body: unknown = await unwrap(
            api.POST('/api/admin/source-connections/{connection_id}/test', {
              params: { path: { connection_id } },
            }),
          )
          const ok = (body as { ok?: unknown } | null)?.ok === true
          return { ok, message: testText(body, ok) }
        }
        const body: unknown = await unwrap(api.POST('/api/admin/keboola/test-connection'))
        return { ok: true, message: testText(body, true) }
      } catch (error) {
        return {
          ok: false,
          message: error instanceof Error ? error.message : testText(null, false),
        }
      }
    },
  }
}

export type EditClient = ReturnType<typeof editApi>
