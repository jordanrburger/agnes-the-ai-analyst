import { ApiError } from '../../api/errors'
import { currentBrand } from '../../brand'
import type { FormValues } from '../../patterns/FormPage'
import type { EditPayload } from './editApi'
import type { RegistryRow } from './types'
import { filtersProblem } from './whereFilters'

export type EditKind = 'bigquery' | 'keboola' | 'generic'

export interface TablePackage {
  id: string
  name: string
}

export function editKind(row: RegistryRow): EditKind {
  const type = (row.source_type ?? '').toLowerCase()
  if (type === 'bigquery') return 'bigquery'
  if (type === 'keboola') return 'keboola'
  return 'generic'
}

const SELECT_STAR_BQ = /^\s*SELECT\s+\*\s+FROM\s+bq\."([^"]+)"\."([^"]+)"\s*$/i

export const FILTER_DOC_KEYS = [
  'where_filters',
  'columns',
  'changed_since',
  'changed_until',
  'limit',
  'file_type',
]
const FILTER_KEYS = [...FILTER_DOC_KEYS, 'fileType']

export const SCHEDULE_REQUIRED =
  'Enter a schedule (e.g. every 6h, daily 03:00) or choose another refresh mode.'

export const FILTER_NOT_SQL_MESSAGE =
  "Keboola materialized source_query must be a JSON filter spec (columns/whereFilters/changedSince), not SQL. Use null for full-table export, or set query_mode='local' for DuckDB-based Keboola pulls."

export function filterUnknownKeysMessage(keys: string[]): string {
  return `Storage API filter has unknown key(s) ${[...keys].sort().join(', ')}; accepted keys are ${FILTER_DOC_KEYS.join(', ')}. A misspelled key would silently export the full table.`
}

export const BQ_ACCESS_OPTIONS = [
  {
    value: 'live',
    label: 'Live from BigQuery',
    hint: 'Each query goes to BQ. No local copy.',
  },
  {
    value: 'synced',
    label: 'Synced locally',
    hint: 'Scheduled SELECT → parquet, queried locally.',
  },
]

export const BQ_SYNC_OPTIONS = [
  { value: 'whole', label: 'Whole table', hint: 'SELECT * on a schedule.' },
  { value: 'custom', label: 'Custom query', hint: 'Filter / aggregate before sync.' },
]

export const KB_MODES = [
  {
    value: 'whole',
    label: 'Whole table (Storage API export)',
    queryMode: 'materialized',
    hint: 'Keboola exports the full table to parquet each tick. Fast for large tables.',
  },
  {
    value: 'direct',
    label: 'Direct extract (extension)',
    queryMode: 'local',
    hint: 'Supports incremental, partitioned, where_filters. A plain full refresh reads through the DuckDB Keboola extension.',
  },
  {
    value: 'custom',
    label: 'Filtered export (Storage API)',
    queryMode: 'materialized',
    hint: 'Optional server-side row filter (JSON spec) before the export.',
  },
  {
    value: 'remote',
    label: 'Live (remote)',
    queryMode: 'remote',
    hint: 'Every query goes straight to Keboola. Nothing syncs.',
  },
]

export const KB_REFRESH_OPTIONS = [
  { value: 'on_change', label: 'When the data changes in Keboola' },
  { value: 'scheduled', label: 'On a schedule' },
  { value: 'manual', label: 'Manually only' },
]

export const KB_STRATEGY_OPTIONS = [
  { value: 'full_refresh', label: 'Full refresh — pull entire table each tick' },
  { value: 'incremental', label: 'Incremental — pull rows changed since last sync' },
  { value: 'partitioned', label: 'Partitioned — per-partition files, per-month/day/year' },
]

export const GENERIC_STRATEGY_OPTIONS = [
  { value: 'full_refresh', label: 'Full Refresh' },
  { value: 'incremental', label: 'Incremental' },
  { value: 'partitioned', label: 'Partitioned' },
]

export const GRANULARITY_OPTIONS = [
  { value: 'month', label: 'Month (default)' },
  { value: 'day', label: 'Day' },
  { value: 'year', label: 'Year' },
]

export const ENFORCEMENT_LABELS: Record<string, string> = {
  service: 'Service',
  passthrough: 'Passthrough',
}

export function kbRefreshHint(mode: string, cycleMinutes = 15): string {
  if (mode === 'on_change')
    return `${currentBrand().full} checks Keboola Storage on every sync cycle (every ${cycleMinutes} min on this instance) and downloads only when the table changed.`
  if (mode === 'scheduled')
    return 'Downloaded whenever the schedule below says it is due, whether or not it changed.'
  return 'Never on the sweep — Sync now, the API, or a Keboola flow trigger.'
}

export function kbModeForRow(row: RegistryRow): string {
  const queryMode = row.query_mode || 'materialized'
  if (queryMode === 'remote') return 'remote'
  if (queryMode === 'local') return 'direct'
  const sourceQuery = (row.source_query ?? '').trim()
  if (!sourceQuery) return 'whole'
  const bucket = row.bucket ?? ''
  const sourceTable = row.source_table ?? ''
  if (bucket && sourceTable) {
    const auto = `SELECT * FROM kbc."${bucket}"."${sourceTable}"`
    if (sourceQuery.replace(/\s+/g, ' ').trim() === auto) return 'whole'
  }
  return 'custom'
}

export function kbCurrentMode(row: RegistryRow): string {
  const mode = KB_MODES.find((m) => m.value === kbModeForRow(row))
  return mode ? `Currently: ${mode.label} → query_mode: ${mode.queryMode}` : ''
}

export function kbRefreshForSchedule(schedule: string | null | undefined): string {
  const s = (schedule ?? '').trim().toLowerCase()
  if (s === 'on_change') return 'on_change'
  if (s === 'manual') return 'manual'
  return 'scheduled'
}

export function bqEnforcementInherit(row: RegistryRow): string {
  const inherited = ENFORCEMENT_LABELS[row.inherited_enforcement_mode ?? 'service'] ?? 'Service'
  const shared = sharedText(row)
  const widened = row.inherited_enforcement_mode === 'passthrough' && shared
  return `Inherit (${inherited}${widened ? ` — ${shared}` : ''})`
}

function sharedText(row: RegistryRow): string {
  const shared = row.enforcement_shared_with ?? []
  return shared.length ? `shares its source with ${shared.join(', ')}` : ''
}

export function bqEnforcementEffective(row: RegistryRow, value: string): string | null {
  const shared = sharedText(row)
  if (!shared || value === 'passthrough' || value === 'inherit') return null
  return `Still reads as Passthrough: it ${shared}, which reads as each person. To widen it, change that table instead.`
}

export function bqModeWarning(row: RegistryRow, access: string): string | null {
  const original = row.query_mode || 'remote'
  const next = access === 'synced' ? 'materialized' : 'remote'
  if (original === next) return null
  if (original === 'materialized')
    return 'Warning: Switching Synced locally → Live from BigQuery will drop the materialized parquet on the next sync. Analysts who already pulled this table will start getting live BQ queries instead of a local copy; the sync schedule becomes ignored.'
  return 'Warning: Switching Live from BigQuery → Synced locally: the next scheduled sync runs a SELECT and writes a parquet. Analysts will start reading the local copy on their next `agnes pull`. Remember to set a sync schedule.'
}

export function bqSourceRef(row: RegistryRow): string {
  if (row.bq_fqn) return row.bq_fqn
  const recovered = SELECT_STAR_BQ.exec(row.source_query ?? '')
  const dataset = row.bucket || recovered?.[1] || ''
  const table = row.source_table || recovered?.[2] || ''
  return dataset && table ? `${dataset}.${table}` : ''
}

export function bqSqlStub(ref: string): string {
  return `SELECT *\nFROM \`${ref.trim().replace(/^`|`$/g, '')}\`\nWHERE …\nLIMIT 1000`
}

function segment(fqn: string | null | undefined, index: number): string {
  const parts = (fqn ?? '').split('.')
  return parts.length === 3 ? (parts[index] ?? '') : ''
}

function text(values: FormValues, key: string): string {
  const value = values[key]
  return typeof value === 'string' ? value.trim() : ''
}

function flag(values: FormValues, key: string): boolean {
  return values[key] === true
}

function orNull(value: string): string | null {
  return value || null
}

function intOrNull(values: FormValues, key: string): number | null {
  const raw = text(values, key)
  if (!raw) return null
  const n = parseInt(raw, 10)
  return Number.isNaN(n) ? null : n
}

function csv(raw: string): string[] {
  return raw
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
}

export function bqInitialValues(row: RegistryRow): FormValues {
  const sq = row.source_query ?? ''
  const recovered = SELECT_STAR_BQ.exec(sq)
  const materialized = (row.query_mode || 'remote') === 'materialized'
  let dataset = row.bucket ?? ''
  let sourceTable = row.source_table ?? ''
  if (!dataset && !sourceTable && recovered) {
    dataset = recovered[1] ?? ''
    sourceTable = recovered[2] ?? ''
  }
  return {
    access: materialized ? 'synced' : 'live',
    sync: materialized && !recovered ? 'custom' : 'whole',
    enforcement: row.enforcement_mode ?? 'inherit',
    dataset,
    source_table: sourceTable,
    project: segment(row.bq_fqn, 0),
    source_query: sq,
    sync_schedule: row.sync_schedule ?? '',
    server_only: row.server_only === true,
    description: row.description ?? '',
  }
}

export function bqPayload(values: FormValues, row: RegistryRow): EditPayload {
  const access = text(values, 'access')
  const sync = text(values, 'sync')
  const dataset = text(values, 'dataset')
  const sourceTable = text(values, 'source_table')
  const payload: EditPayload = {
    description: orNull(text(values, 'description')),
    source_type: 'bigquery',
    sync_schedule: orNull(text(values, 'sync_schedule')),
  }
  if (access === 'synced' && sync === 'custom') {
    payload.query_mode = 'materialized'
    payload.server_only = flag(values, 'server_only')
    payload.source_query = text(values, 'source_query')
    if ((row.query_mode || 'remote') !== 'materialized') {
      payload.bucket = null
      payload.source_table = null
    }
  } else if (access === 'synced') {
    payload.query_mode = 'materialized'
    payload.server_only = flag(values, 'server_only')
    payload.source_query = `SELECT * FROM bq."${dataset}"."${sourceTable}"`
    payload.bucket = orNull(dataset)
    payload.source_table = orNull(sourceTable)
  } else {
    const project = text(values, 'project')
    const initial = bqInitialValues(row)
    const originalFqnDataset = segment(row.bq_fqn, 1)
    const datasetForFqn =
      row.bq_fqn && dataset === initial.dataset && originalFqnDataset ? originalFqnDataset : dataset
    payload.query_mode = 'remote'
    payload.server_only = false
    payload.bucket = orNull(dataset)
    payload.source_table = orNull(sourceTable)
    payload.source_query = null
    payload.bq_fqn =
      project && datasetForFqn && sourceTable ? `${project}.${datasetForFqn}.${sourceTable}` : null
  }
  const enforcement = text(values, 'enforcement')
  if (enforcement !== (row.enforcement_mode ?? 'inherit')) payload.enforcement_mode = enforcement
  return payload
}

export function kbInitialValues(row: RegistryRow): FormValues {
  const mode = kbModeForRow(row)
  const refresh = kbRefreshForSchedule(row.sync_schedule)
  return {
    mode,
    connection_id: row.connection_id ?? '',
    bucket: row.bucket ?? '',
    source_table: row.source_table ?? '',
    filter: mode === 'custom' ? (row.source_query ?? '').trim() : '',
    refresh,
    schedule: refresh === 'scheduled' ? (row.sync_schedule ?? '') : '',
    description: row.description ?? '',
    primary_key: (row.primary_key ?? []).join(', '),
    server_only: row.server_only === true,
    strategy: row.sync_strategy || 'full_refresh',
    window_days: row.incremental_window_days != null ? String(row.incremental_window_days) : '',
    max_history_days: row.max_history_days != null ? String(row.max_history_days) : '',
    partition_by: row.partition_by ?? '',
    granularity: row.partition_granularity || 'month',
    chunk_days: row.initial_load_chunk_days != null ? String(row.initial_load_chunk_days) : '',
    where_filters: row.where_filters ? JSON.stringify(row.where_filters, null, 2) : '',
  }
}

export function kbFilterSpecIssue(sourceQuery: string): string | null {
  const raw = sourceQuery.trim()
  if (!raw) return null
  if (/^(SELECT|WITH)\b/i.test(raw)) return FILTER_NOT_SQL_MESSAGE
  let parsed: unknown
  try {
    parsed = JSON.parse(raw)
  } catch (e) {
    return `Storage API filter must be valid JSON — ${e instanceof Error ? e.message : String(e)}`
  }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed))
    return 'Storage API filter must be a JSON object, e.g. {"where_filters": [ ... ]}.'
  const unknown = Object.keys(parsed).filter((k) => !FILTER_KEYS.includes(k))
  return unknown.length ? filterUnknownKeysMessage(unknown) : null
}

function kbSchedule(values: FormValues): string | null {
  const refresh = text(values, 'refresh')
  if (refresh === 'on_change') return 'on_change'
  if (refresh === 'manual') return 'manual'
  const schedule = text(values, 'schedule')
  if (refresh === 'scheduled' && !schedule)
    throw new ApiError(SCHEDULE_REQUIRED, 422, [{ field: 'schedule', message: SCHEDULE_REQUIRED }])
  return schedule || null
}

function kbWhereFilters(values: FormValues): EditPayload['where_filters'] {
  const raw = text(values, 'where_filters')
  if (!raw) return null
  const problem = filtersProblem(raw)
  if (problem) throw new Error(problem)
  try {
    return JSON.parse(raw) as EditPayload['where_filters']
  } catch (e) {
    throw new Error(`where_filters: invalid JSON — ${e instanceof Error ? e.message : String(e)}`, {
      cause: e,
    })
  }
}

export function kbPayload(values: FormValues, row?: RegistryRow): EditPayload {
  const payload = kbBasePayload(values)
  if (row && 'connection_id' in values) {
    const connection = text(values, 'connection_id')
    if (connection !== (row.connection_id ?? '')) payload.connection_id = orNull(connection)
  }
  return payload
}

function kbBasePayload(values: FormValues): EditPayload {
  const mode = text(values, 'mode')
  const bucket = text(values, 'bucket')
  const sourceTable = text(values, 'source_table')
  const primaryKey = csv(text(values, 'primary_key'))
  const description = orNull(text(values, 'description'))
  if (mode === 'remote') {
    return {
      query_mode: 'remote',
      bucket,
      source_table: sourceTable,
      primary_key: primaryKey,
      server_only: false,
      description,
    }
  }
  if (mode === 'direct') {
    const strategy = text(values, 'strategy') || 'full_refresh'
    const payload: EditPayload = {
      query_mode: 'local',
      bucket,
      source_table: sourceTable,
      primary_key: primaryKey,
      sync_strategy: strategy,
      server_only: flag(values, 'server_only'),
      sync_schedule: kbSchedule(values),
      description,
      incremental_window_days: null,
      max_history_days: null,
      partition_by: null,
      partition_granularity: null,
      initial_load_chunk_days: null,
      where_filters: null,
    }
    if (strategy === 'incremental' || strategy === 'partitioned') {
      payload.incremental_window_days = intOrNull(values, 'window_days')
      payload.max_history_days = intOrNull(values, 'max_history_days')
    }
    if (strategy === 'partitioned') {
      payload.partition_by = orNull(text(values, 'partition_by'))
      payload.partition_granularity = text(values, 'granularity') || null
      payload.initial_load_chunk_days = intOrNull(values, 'chunk_days')
    }
    if (strategy !== 'incremental') payload.where_filters = kbWhereFilters(values)
    return payload
  }
  const common: EditPayload = {
    query_mode: 'materialized',
    primary_key: primaryKey,
    server_only: flag(values, 'server_only'),
    sync_schedule: kbSchedule(values),
    description,
  }
  if (mode === 'custom') {
    const filter = text(values, 'filter')
    const issue = kbFilterSpecIssue(filter)
    if (issue) throw new Error(issue)
    return {
      ...common,
      bucket,
      source_table: sourceTable,
      source_query: filter || null,
    }
  }
  return { ...common, bucket, source_table: sourceTable, source_query: null }
}

export function genericInitialValues(row: RegistryRow): FormValues {
  return {
    sync_strategy: row.sync_strategy || 'full_refresh',
    primary_key: (row.primary_key ?? []).join(', '),
    description: row.description ?? '',
  }
}

export function genericPayload(values: FormValues): EditPayload {
  return {
    sync_strategy: text(values, 'sync_strategy'),
    primary_key: csv(text(values, 'primary_key')),
    description: orNull(text(values, 'description')),
  }
}

export function editInitialValues(row: RegistryRow): FormValues {
  const kind = editKind(row)
  if (kind === 'bigquery') return bqInitialValues(row)
  if (kind === 'keboola') return kbInitialValues(row)
  return genericInitialValues(row)
}

export function editPayload(row: RegistryRow, values: FormValues): EditPayload {
  const kind = editKind(row)
  if (kind === 'bigquery') return bqPayload(values, row)
  if (kind === 'keboola') return kbPayload(values, row)
  return genericPayload(values)
}

export const RETIRED_NOTE_MAX = 500

export function retireInitialValues(row: RegistryRow): FormValues {
  return {
    retired: row.retired_at != null,
    replaced_by: row.replaced_by ?? '',
    retired_note: row.retired_note ?? '',
  }
}

export function isRetired(values: FormValues): boolean {
  return flag(values, 'retired')
}

export function retirePayload(values: FormValues): EditPayload {
  if (!isRetired(values)) return { retired: false }
  return {
    retired: true,
    replaced_by: orNull(text(values, 'replaced_by')),
    retired_note: orNull(text(values, 'retired_note')),
  }
}
