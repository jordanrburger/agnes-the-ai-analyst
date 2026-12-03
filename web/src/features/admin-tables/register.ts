import type { components } from '../../api/schema'
import { currentBrand } from '../../brand'
import type { AdminTablesClient } from './api'
import { SCHEDULE_REQUIRED } from './editForm'
import { filtersProblem } from './whereFilters'
import { pluralWord } from '../../patterns/pluralize'

type RegisterRequest = components['schemas']['RegisterTableRequest']

export type RegisterSource = 'keboola' | 'bigquery' | 'databricks' | 'snowflake'
export type RegisterMode =
  | 'whole'
  | 'direct'
  | 'custom'
  | 'remote'
  | 'live'
  | 'synced_whole'
  | 'synced_custom'
export type RefreshMode = 'on_change' | 'scheduled' | 'manual'
export type SyncStrategy = 'full_refresh' | 'incremental' | 'partitioned'
export type Enforcement = 'inherit' | 'service' | 'passthrough'
export type Granularity = 'month' | 'day' | 'year'

export interface PickedTable {
  key: string
  bucket: string
  table: string
  path: string
}

export interface RegisterForm {
  source: RegisterSource
  mode: RegisterMode
  connectionId: string
  tables: PickedTable[]
  folder: string
  description: string
  viewName: string
  refresh: RefreshMode
  schedule: string
  serverOnly: boolean
  project: string
  customQuery: string
  primaryKey: string
  enforcement: Enforcement
  strategy: SyncStrategy
  windowDays: string
  maxHistoryDays: string
  partitionBy: string
  granularity: Granularity
  chunkDays: string
  whereFilters: string
}

export interface ModeOption {
  value: RegisterMode
  title: string
  description: string
  custom?: boolean
}

export interface SourceSpec {
  label: string
  title: string
  modes: readonly ModeOption[]
  defaultMode: RegisterMode
  bucketLabel: string
  connectionPicker: boolean
  browse: 'keboola' | 'bigquery' | 'snowflake' | 'manual'
}

const LIVE_SYNCED = (label: string, liveDescription: string): readonly ModeOption[] => [
  { value: 'live', title: `Live from ${label}`, description: liveDescription },
  {
    value: 'synced_whole',
    title: 'Synced, whole table',
    description: 'SELECT * on a schedule. No SQL required.',
  },
  {
    value: 'synced_custom',
    title: 'Synced, custom query',
    description: 'Filter or aggregate before the sync.',
    custom: true,
  },
]

export const SOURCES: Record<RegisterSource, SourceSpec> = {
  keboola: {
    label: 'Keboola',
    title: 'Register Keboola tables',
    bucketLabel: 'bucket.table',
    connectionPicker: true,
    browse: 'keboola',
    defaultMode: 'whole',
    modes: [
      {
        value: 'whole',
        title: 'Whole table (Storage API export)',
        description: 'Keboola exports the full table to parquet each tick. Fast for large tables.',
      },
      {
        value: 'direct',
        title: 'Direct extract (extension)',
        description:
          'Supports incremental, partitioned and row filters. A plain full refresh reads through the DuckDB Keboola extension.',
      },
      {
        value: 'custom',
        title: 'Filtered export (Storage API)',
        description: 'Optional server-side row filter (JSON spec) before the export.',
        custom: true,
      },
      {
        value: 'remote',
        title: 'Live (remote)',
        description: 'Every query goes straight to Keboola. Nothing syncs.',
      },
    ],
  },
  bigquery: {
    label: 'BigQuery',
    title: 'Register BigQuery tables',
    bucketLabel: 'dataset.table',
    connectionPicker: false,
    browse: 'bigquery',
    defaultMode: 'live',
    modes: LIVE_SYNCED('BigQuery', 'Each query goes straight to BigQuery. Always current.'),
  },
  databricks: {
    label: 'Databricks',
    title: 'Register Databricks tables',
    bucketLabel: 'schema.table',
    connectionPicker: false,
    browse: 'manual',
    defaultMode: 'synced_whole',
    modes: LIVE_SYNCED('Databricks', 'Each query goes to the SQL warehouse.'),
  },
  snowflake: {
    label: 'Snowflake',
    title: 'Register Snowflake tables',
    bucketLabel: 'schema.table',
    connectionPicker: true,
    browse: 'snowflake',
    defaultMode: 'live',
    modes: LIVE_SYNCED('Snowflake', 'Each query runs through the DuckDB Snowflake extension.'),
  },
}

export const REFRESH_HINTS: Record<RefreshMode, string> = {
  get on_change() {
    return `${currentBrand().full} checks Keboola Storage on every sync cycle and downloads only when the table changed.`
  },
  scheduled: 'Downloaded whenever the schedule below says it is due, whether or not it changed.',
  manual: 'Never on the sweep. Use Sync now, the API, or a Keboola flow trigger.',
}

export interface ModeShape {
  schedule: boolean
  serverOnly: boolean
  project: boolean
  enforcement: boolean
  sql: boolean
  filter: boolean
  strategy: boolean
  refresh: boolean
  primaryKey: boolean
}

export function modeShape(source: RegisterSource, mode: RegisterMode, strategy: SyncStrategy) {
  const keboola = source === 'keboola'
  const live = keboola ? mode === 'remote' : mode === 'live'
  const shape: ModeShape = {
    schedule: !live,
    serverOnly: !live,
    project: source === 'bigquery' && live,
    enforcement: source === 'bigquery',
    sql: !keboola && mode === 'synced_custom',
    filter: keboola && (mode === 'custom' || (mode === 'direct' && strategy !== 'incremental')),
    strategy: keboola && mode === 'direct',
    refresh: keboola && !live,
    primaryKey: keboola,
  }
  return shape
}

export function emptyForm(source: RegisterSource): RegisterForm {
  return {
    source,
    mode: SOURCES[source].defaultMode,
    connectionId: '',
    tables: [],
    folder: '',
    description: '',
    viewName: '',
    refresh: 'on_change',
    schedule: '',
    serverOnly: false,
    project: '',
    customQuery: '',
    primaryKey: '',
    enforcement: 'inherit',
    strategy: 'full_refresh',
    windowDays: '',
    maxHistoryDays: '',
    partitionBy: '',
    granularity: 'month',
    chunkDays: '',
    whereFilters: '',
  }
}

export function registryName(table: string): string {
  const name = table
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, '_')
    .replace(/^_+|_+$/g, '')
  if (!name) return 'table'
  return /^[0-9]/.test(name) ? `t_${name}` : name
}

export function splitManual(raw: string): { bucket: string; table: string } | null {
  const parts = raw.trim().split('.')
  const table = parts.pop() ?? ''
  const bucket = parts.join('.')
  return bucket && table ? { bucket, table } : null
}

function intOrNull(text: string): number | null {
  const value = parseInt(text.trim(), 10)
  return Number.isNaN(value) ? null : value
}

function textOrNull(text: string): string | null {
  return text.trim() || null
}

function quoted(value: string): string {
  return `"${value.replace(/"/g, '""')}"`
}

type Filters = Record<string, unknown>[]

function parseFilters(text: string): Filters | null {
  if (!text.trim()) return []
  try {
    const parsed: unknown = JSON.parse(text)
    return Array.isArray(parsed) ? (parsed as Filters) : null
  } catch {
    return null
  }
}

export function validateRegister(form: RegisterForm): string | null {
  const shape = modeShape(form.source, form.mode, form.strategy)
  if (form.tables.length === 0) return 'Tick at least one table to register.'
  if (shape.sql && !form.customQuery.trim()) return 'SQL is required for a custom query.'
  if (shape.sql && form.tables.length > 1)
    return 'A custom query registers one table. Pick a single table or another access mode.'
  if (form.source === 'keboola' && form.mode === 'custom' && form.tables.length > 1)
    return 'A filtered export registers one table. Pick a single table or another access mode.'
  if (shape.refresh && form.refresh === 'scheduled' && !form.schedule.trim())
    return SCHEDULE_REQUIRED
  if (shape.strategy && form.strategy === 'partitioned' && !form.partitionBy.trim())
    return 'A partition-by column is required for the partitioned strategy.'
  if (shape.filter && parseFilters(form.whereFilters) === null)
    return 'The row filter must be a JSON array of filters.'
  if (shape.filter) return filtersProblem(form.whereFilters)
  return null
}

function resolvedSchedule(form: RegisterForm, shape: ModeShape): string | null {
  if (!shape.schedule) return null
  if (shape.refresh && form.refresh !== 'scheduled') return form.refresh
  return textOrNull(form.schedule)
}

export function buildPayload(form: RegisterForm, picked: PickedTable): RegisterRequest {
  const { source, mode } = form
  const shape = modeShape(source, mode, form.strategy)
  const name =
    form.tables.length === 1 && form.viewName.trim()
      ? form.viewName.trim()
      : registryName(picked.table)
  const filters = shape.filter ? parseFilters(form.whereFilters) : null
  const schedule = resolvedSchedule(form, shape)
  const serverOnly = shape.serverOnly && form.serverOnly
  const common = {
    name,
    source_type: source,
    description: textOrNull(form.description),
    folder: textOrNull(form.folder),
    defer_rebuild: false,
    profile_after_sync: source === 'keboola',
    sync_strategy: 'full_refresh',
  }
  const table = { bucket: picked.bucket, source_table: picked.table }

  if (source === 'keboola') {
    const keys = form.primaryKey
      .split(',')
      .map((v) => v.trim())
      .filter(Boolean)
    const withKey = {
      ...common,
      primary_key: keys.length ? keys : null,
      connection_id: textOrNull(form.connectionId),
    }
    if (mode === 'remote') return { ...withKey, ...table, query_mode: 'remote', server_only: false }
    if (mode === 'custom')
      return {
        ...withKey,
        ...table,
        query_mode: 'materialized',
        server_only: serverOnly,
        sync_schedule: schedule,
        source_query: filters?.length ? JSON.stringify({ where_filters: filters }) : null,
      }
    if (mode === 'direct') {
      const incremental = form.strategy === 'incremental'
      const partitioned = form.strategy === 'partitioned'
      return {
        ...withKey,
        ...table,
        query_mode: 'local',
        server_only: serverOnly,
        sync_schedule: schedule,
        sync_strategy: form.strategy,
        ...(incremental || partitioned
          ? {
              incremental_window_days: intOrNull(form.windowDays),
              max_history_days: intOrNull(form.maxHistoryDays),
            }
          : {}),
        ...(partitioned
          ? {
              partition_by: textOrNull(form.partitionBy),
              partition_granularity: form.granularity,
              initial_load_chunk_days: intOrNull(form.chunkDays),
            }
          : {}),
        ...(incremental ? {} : { where_filters: filters?.length ? filters : null }),
      }
    }
    return {
      ...withKey,
      ...table,
      query_mode: 'materialized',
      server_only: serverOnly,
      sync_schedule: schedule,
    }
  }

  const custom = mode === 'synced_custom'
  const whole = mode === 'synced_whole'
  const base = {
    ...common,
    sync_schedule: schedule,
    ...(source === 'snowflake' ? { connection_id: textOrNull(form.connectionId) } : {}),
    ...(source === 'bigquery' && form.enforcement !== 'inherit'
      ? { enforcement_mode: form.enforcement }
      : {}),
  }
  if (custom)
    return {
      ...base,
      query_mode: 'materialized',
      source_query: form.customQuery.trim(),
      server_only: serverOnly,
    }
  if (whole) {
    const query =
      source === 'bigquery'
        ? `SELECT * FROM bq.${quoted(picked.bucket)}.${quoted(picked.table)}`
        : source === 'snowflake'
          ? `SELECT * FROM sf.${quoted(picked.bucket)}.${quoted(picked.table)}`
          : null
    return {
      ...base,
      ...table,
      query_mode: 'materialized',
      server_only: serverOnly,
      ...(query ? { source_query: query } : {}),
    }
  }
  const project = form.project.trim()
  return {
    ...base,
    ...table,
    query_mode: 'remote',
    server_only: false,
    ...(source === 'bigquery'
      ? { bq_fqn: project ? `${project}.${picked.bucket}.${picked.table}` : null }
      : {}),
  }
}

export function shouldSync(form: RegisterForm): boolean {
  if (form.source !== 'keboola') return false
  return form.mode !== 'remote'
}

export interface RegisterOutcome {
  source: RegisterSource
  tables: PickedTable[]
  registered: string[]
  failed: { table: PickedTable | undefined; reason: unknown }[]
  warnings: string[]
  syncError: unknown
  synced: boolean
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : 'Request failed.'
}

export async function registerPicked(
  client: AdminTablesClient,
  form: RegisterForm,
  { sync = shouldSync(form) }: { sync?: boolean } = {},
): Promise<RegisterOutcome> {
  const { tables } = form
  const results = await Promise.allSettled(
    tables.map((t) => client.register(buildPayload(form, t))),
  )
  const registered = results.flatMap((r) => (r.status === 'fulfilled' ? [r.value.id] : []))
  const warnings = results.flatMap((r) =>
    r.status === 'fulfilled' ? responseWarnings(r.value) : [],
  )
  const syncError =
    sync && registered.length > 0
      ? await client.sync(registered).then(
          () => null,
          (error: unknown) => error,
        )
      : null
  const failed = results.flatMap((r, i) =>
    r.status === 'rejected' ? [{ table: tables[i], reason: r.reason as unknown }] : [],
  )
  return {
    source: form.source,
    tables,
    registered,
    failed,
    warnings,
    syncError,
    synced: sync && registered.length > 0,
  }
}

export function responseWarnings(body: unknown): string[] {
  const warnings = (body as { warnings?: unknown } | null)?.warnings
  return Array.isArray(warnings) ? warnings.filter((w): w is string => typeof w === 'string') : []
}

export function registerMessage({ source, tables, failed, syncError, synced }: RegisterOutcome): {
  text: string
  tone: 'success' | 'error'
} {
  const done = tables.length - failed.length
  if (failed.length === 0) {
    const what = done === 1 ? `“${tables[0]?.table ?? ''}”` : `${done} tables`
    if (syncError)
      return {
        text: `Registered ${what}, but the first sync could not start: ${errorText(syncError)} Select ${pluralWord(done, 'it', 'them')} and choose Sync now.`,
        tone: 'error',
      }
    return {
      text: synced
        ? `Registered ${what}. ${pluralWord(done, 'Its', 'Their')} first sync has started.`
        : `Registered ${what}.`,
      tone: 'success',
    }
  }
  const first = failed[0]
  const label = SOURCES[source].label
  return {
    text:
      tables.length === 1
        ? `Could not register “${first?.table?.table ?? ''}”: ${errorText(first?.reason)} Check the table still exists in ${label}, then try again.`
        : `${failed.length} of ${tables.length} tables could not be registered: ${errorText(first?.reason)} ${done > 0 ? (syncError ? `The rest were registered, but their first sync could not start: ${errorText(syncError)} Select them and choose Sync now. ` : synced ? 'The rest were registered and their first sync has started. ' : 'The rest were registered. ') : ''}Untick the ones already listed and try again.`,
    tone: 'error',
  }
}
