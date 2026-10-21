import {
  ConnectionSaveError,
  connectionRefusal,
  type Confirmations,
  type SnowflakeClient,
} from './snowflake'
import type { ConnectionTest, RegisterTableBody, SourceConnection } from './types'

export interface DbxForm {
  host: string
  warehouseId: string
  catalog: string
  token: string
  semantic: boolean
}

export const EMPTY_DBX_FORM: DbxForm = {
  host: '',
  warehouseId: '',
  catalog: '',
  token: '',
  semantic: false,
}

const text = (v: unknown) => (typeof v === 'string' ? v : '')

export function dbxFormFrom(row: SourceConnection | undefined): DbxForm {
  if (!row || typeof row.config !== 'object' || row.config === null) return EMPTY_DBX_FORM
  return {
    ...EMPTY_DBX_FORM,
    host: text(row.config.host),
    warehouseId: text(row.config.warehouse_id),
    catalog: text(row.config.catalog),
  }
}

export type HostCheck = { host: string; problem: null } | { host: null; problem: string }

export function normalizeHost(raw: string): HostCheck {
  const trimmed = raw.trim().replace(/\/+$/, '')
  if (/^http:\/\//i.test(trimmed))
    return { host: null, problem: 'Databricks host must use https://, not http://.' }
  const withScheme = /^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed) ? trimmed : `https://${trimmed}`
  const invalid = (why: string) => ({
    host: null,
    problem: `Databricks host is not a valid URL: ${why}`,
  })
  let url: URL
  try {
    url = new URL(withScheme)
  } catch {
    return invalid('it is missing a hostname.')
  }
  if (url.protocol !== 'https:')
    return { host: null, problem: 'Databricks host must use https://, not http://.' }
  if (!url.hostname) return invalid('it is missing a hostname.')
  if (url.username || url.password) return invalid('it must not contain userinfo (user:pass@).')
  if (url.pathname && url.pathname !== '/')
    return invalid('it must be a bare workspace URL with no path.')
  if (url.search)
    return invalid(
      'remove the query string, for example the trailing ?o=... copied from the browser.',
    )
  if (url.hash) return invalid('it must be a bare workspace URL with no #fragment.')
  return { host: `https://${url.host}`, problem: null }
}

export function checkDbxForm(form: DbxForm, row: SourceConnection | undefined): string | null {
  if (![form.host, form.warehouseId, form.catalog].every((v) => v.trim()))
    return 'Host, warehouse ID and catalog are required.'
  const host = normalizeHost(form.host)
  if (host.problem) return host.problem
  if (!form.token.trim() && !row?.has_secret) return 'Databricks token is required.'
  return null
}

export interface DbxClient extends Pick<
  SnowflakeClient,
  'updateConnection' | 'createDefaultConnection' | 'storeSecret'
> {
  testConnection: (id: string) => Promise<ConnectionTest>
}

export interface DbxSaved {
  id: string
  waitNote: string | null
}

const detailOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

export async function saveDatabricks(
  client: DbxClient,
  form: DbxForm,
  row: SourceConnection | undefined,
  confirm: Confirmations,
  savedId: string | null = null,
): Promise<DbxSaved> {
  const host = normalizeHost(form.host)
  if (host.problem) throw new ConnectionSaveError(host.problem)
  const config = {
    host: host.host,
    warehouse_id: form.warehouseId.trim(),
    catalog: form.catalog.trim(),
  }
  let id: string
  try {
    const existing = row?.id ?? savedId
    id = existing
      ? (await client.updateConnection(existing, { config }, confirm)).id
      : (await client.createDefaultConnection('databricks', 'databricks', config, confirm)).id
  } catch (error) {
    const refusal = connectionRefusal(error, 'Databricks')
    throw new ConnectionSaveError(
      refusal ? refusal.text : `Could not save Databricks settings: ${detailOf(error)}`,
      refusal,
    )
  }
  if (form.token.trim()) {
    try {
      await client.storeSecret(id, form.token.trim(), 'storage')
    } catch (error) {
      throw new ConnectionSaveError(
        `Databricks settings were saved, but the token was not (${detailOf(error)}). Paste it again and continue.`,
        null,
        id,
      )
    }
  }
  const probe = await client.testConnection(id).catch((error: unknown): ConnectionTest => ({
    ok: false,
    error: detailOf(error),
  }))
  if (!probe.ok)
    throw new ConnectionSaveError(
      `Connection saved, but the test failed: ${probe.error ?? probe.detail ?? 'unknown error'}`,
      null,
      id,
    )
  const waitNote = probe.wait
    ? (probe.detail ??
      `The warehouse is ${probe.status ?? 'not running'} — the first query will wait for it.`)
    : null
  return { id, waitNote }
}

export interface DbxRow {
  key: string
  schema: string
  table: string
}

const rowKey = (r: Pick<DbxRow, 'schema' | 'table'>) =>
  `dbx:${r.schema.trim().toLowerCase()}.${r.table.trim().toLowerCase()}`

export const dbxRowKey = rowKey

export function dbxTableName(schema: string, table: string): string {
  const id = `${schema}_${table}`
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, '_')
    .replace(/^_+|_+$/g, '')
  if (!id) return 'dbx_table'
  return /^[0-9]/.test(id) ? `_${id}` : id
}

export interface DbxRowsCheck {
  ready: DbxRow[]
  problem: string | null
}

export function checkDbxRows(rows: readonly DbxRow[]): DbxRowsCheck {
  const filled = rows.filter((r) => r.schema.trim() || r.table.trim())
  const half = filled.find((r) => !r.schema.trim() || !r.table.trim())
  if (half)
    return {
      ready: [],
      problem: `“${half.schema.trim() || half.table.trim()}” needs both a schema and a table.`,
    }
  const seen = new Set<string>()
  const names = new Map<string, DbxRow>()
  for (const r of filled) {
    const key = rowKey(r)
    if (seen.has(key))
      return {
        ready: [],
        problem: `“${r.schema.trim()}.${r.table.trim()}” is listed twice. Remove one of the rows.`,
      }
    seen.add(key)
    const name = dbxTableName(r.schema.trim(), r.table.trim())
    const other = names.get(name)
    if (other)
      return {
        ready: [],
        problem: `${other.schema.trim()}.${other.table.trim()} and ${r.schema.trim()}.${r.table.trim()} would both be registered as “${name}”. Register one of them from Tables with another name.`,
      }
    names.set(name, r)
  }
  return { ready: filled, problem: null }
}

export function dbxRegisterBody(row: DbxRow, connectionId: string | null): RegisterTableBody {
  return {
    name: dbxTableName(row.schema.trim(), row.table.trim()),
    source_type: 'databricks',
    bucket: row.schema.trim(),
    source_table: row.table.trim(),
    query_mode: 'materialized',
    ...(connectionId ? { connection_id: connectionId } : {}),
    description: 'Added via the Data sources wizard',
    defer_rebuild: false,
    profile_after_sync: false,
    server_only: false,
    sync_strategy: 'full_refresh',
  }
}
