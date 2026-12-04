import { ApiError } from '../../api/errors'
import { currentBrand } from '../../brand'
import { passesRegisterCheck } from './tablePicks'
import type { RegisterTableBody, SourceConnection } from './types'

export type EnforcementMode = 'service' | 'passthrough'

export const ENFORCEMENT_MODES: readonly { value: EnforcementMode; label: string }[] = [
  { value: 'service', label: 'Service' },
  { value: 'passthrough', label: 'Passthrough' },
]

export const BQ_SERVICE_ACCOUNT = 'BIGQUERY_SERVICE_ACCOUNT_JSON'

export interface BqRow {
  key: string
  dataset: string
  table: string
}

export const bqRowKey = (row: Pick<BqRow, 'dataset' | 'table'>) =>
  `bq:${row.dataset.trim()}.${row.table.trim()}`

export function connectionMode(connection: SourceConnection | undefined): EnforcementMode {
  return connection?.enforcement_mode === 'passthrough' ? 'passthrough' : 'service'
}

export function defaultConnection(rows: readonly SourceConnection[]): SourceConnection | undefined {
  return rows.find((c) => c.is_default)
}

export type BqSave =
  | { kind: 'none' }
  | { kind: 'update'; id: string; mode: EnforcementMode }
  | { kind: 'create'; project: string; mode: EnforcementMode }
  | { kind: 'refuse'; message: string }

export function planBigQuerySave(
  existing: SourceConnection | undefined,
  mode: EnforcementMode,
  project: string,
): BqSave {
  if (existing)
    return connectionMode(existing) === mode
      ? { kind: 'none' }
      : { kind: 'update', id: existing.id, mode }
  const named = project.trim()
  if (named) return { kind: 'create', project: named, mode }
  if (mode === 'passthrough')
    return {
      kind: 'refuse',
      message:
        'Enter the GCP project: passthrough is stored on a BigQuery connection, and this instance has none yet.',
    }
  return { kind: 'none' }
}

const reasonText = (brand: string): Record<string, string> => ({
  passthrough_blocked_by_materialized:
    'Passthrough cannot apply while these BigQuery tables are materialized (a saved server-side copy).',
  passthrough_blocked_by_ducklake_file_catalog:
    'Passthrough is not available while the DuckLake analytics catalog is a DuckDB file.',
  local_copy_forbidden: `This BigQuery table reads as each person, so ${brand} cannot keep a synced copy of it.`,
  enforcement_mode_would_widen:
    "This change makes BigQuery tables read with the service identity instead of each person's own access.",
  enforcement_change_in_progress: 'Another change to BigQuery access is being saved right now.',
})

interface RefusalDetail {
  reason?: unknown
  tables?: unknown
  hint?: unknown
}

function refusal(error: unknown): RefusalDetail | null {
  if (!(error instanceof ApiError)) return null
  const detail = error.detail
  return detail && typeof detail === 'object' ? (detail as RefusalDetail) : null
}

export function widenTables(error: unknown): string[] | null {
  const detail = refusal(error)
  if (!(error instanceof ApiError) || error.status !== 409) return null
  if (detail?.reason !== 'enforcement_mode_would_widen') return null
  return Array.isArray(detail.tables) ? detail.tables.map(String) : []
}

export function refusalText(error: unknown, fallback: string): string {
  const detail = refusal(error)
  const reason =
    typeof detail?.reason === 'string' ? reasonText(currentBrand().full)[detail.reason] : undefined
  if (!reason) return error instanceof Error && error.message ? error.message : fallback
  const parts = [reason]
  if (Array.isArray(detail?.tables) && detail.tables.length > 0)
    parts.push(`Tables: ${detail.tables.map(String).join(', ')}.`)
  if (typeof detail?.hint === 'string' && detail.hint) parts.push(detail.hint)
  return parts.join(' ')
}

export interface BqRowsCheck {
  ready: BqRow[]
  problem: string | null
}

export function checkBqRows(rows: readonly BqRow[]): BqRowsCheck {
  const filled = rows.filter((r) => r.dataset.trim() || r.table.trim())
  const half = filled.find((r) => !r.dataset.trim() || !r.table.trim())
  if (half)
    return {
      ready: [],
      problem: `“${half.dataset.trim() || half.table.trim()}” needs both a dataset and a table.`,
    }
  const invalid = filled.find((r) => !passesRegisterCheck(r.table))
  if (invalid)
    return {
      ready: [],
      problem: `“${invalid.table.trim()}” is not a valid table name — use lowercase letters, digits and underscores, starting with a letter. Register it from Tables with another name.`,
    }
  const seen = new Set<string>()
  const twice = filled.find((r) => {
    const key = bqRowKey(r)
    if (seen.has(key)) return true
    seen.add(key)
    return false
  })
  if (twice)
    return {
      ready: [],
      problem: `“${twice.dataset.trim()}.${twice.table.trim()}” is listed twice. Remove one of the rows.`,
    }
  return { ready: filled, problem: null }
}

export function bqRegisterBody(row: BqRow): RegisterTableBody {
  return {
    name: row.table.trim(),
    source_type: 'bigquery',
    bucket: row.dataset.trim(),
    source_table: row.table.trim(),
    query_mode: 'remote',
    description: 'Added via the Data sources wizard',
    defer_rebuild: false,
    profile_after_sync: false,
    server_only: false,
    sync_strategy: 'full_refresh',
  }
}
