import { ApiError } from '../../api/errors'
import { matchesAllTerms } from '../../patterns/quickFilter'
import type { TreeNode } from '../../patterns/TreePicker'
import { MODE_LABELS } from '../admin-tables/model'
import { refusalText, widenTables } from './bigquery'
import type { RegisterTableBody, SourceConnection, SourceTablesListing } from './types'
import { pluralize } from '../../patterns/pluralize'

export type SfAuth = 'password' | 'key_pair'
export type SfMode = 'remote' | 'materialized'

export const SF_AUTH_TYPES: readonly { value: SfAuth; label: string }[] = [
  { value: 'key_pair', label: 'Key-pair' },
  { value: 'password', label: 'Password' },
]

export const SF_MODES: readonly { value: SfMode; label: string }[] = (
  ['remote', 'materialized'] as const
).map((value) => ({ value, label: MODE_LABELS[value] ?? value }))

export interface SfForm {
  account: string
  user: string
  authType: SfAuth
  password: string
  privateKey: string
  passphrase: string
  database: string
  warehouse: string
  role: string
  semantic: boolean
}

export const EMPTY_SF_FORM: SfForm = {
  account: '',
  user: '',
  authType: 'key_pair',
  password: '',
  privateKey: '',
  passphrase: '',
  database: '',
  warehouse: '',
  role: '',
  semantic: false,
}

export function configOf(row: SourceConnection | undefined): Record<string, unknown> {
  return row && typeof row.config === 'object' && row.config !== null ? row.config : {}
}

const text = (v: unknown) => (typeof v === 'string' ? v : '')

export function storedAuth(row: SourceConnection | undefined): SfAuth | null {
  if (!row) return null
  return configOf(row).auth_type === 'key_pair' ? 'key_pair' : 'password'
}

export function sfFormFrom(row: SourceConnection | undefined): SfForm {
  if (!row) return EMPTY_SF_FORM
  const config = configOf(row)
  return {
    ...EMPTY_SF_FORM,
    account: text(config.account),
    user: text(config.user),
    authType: storedAuth(row) ?? 'key_pair',
    database: text(config.database),
    warehouse: text(config.warehouse),
    role: text(config.role),
  }
}

const AUTH_WORD: Record<SfAuth, string> = { password: 'password', key_pair: 'private key' }

export function checkSfForm(form: SfForm, row: SourceConnection | undefined): string | null {
  if (![form.account, form.user, form.database, form.warehouse].every((v) => v.trim()))
    return 'Account, user, database and warehouse are required.'
  const typed = form.authType === 'password' ? form.password.trim() : form.privateKey.trim()
  if (typed) return null
  const stored = storedAuth(row)
  if (stored && stored !== form.authType)
    return form.authType === 'password'
      ? 'Switching to password authentication needs the password — the stored credential is the private key.'
      : 'Switching to key-pair authentication needs the private key — the stored credential is the password.'
  if (stored && row?.has_secret) return null
  return form.authType === 'password'
    ? 'Snowflake password is required.'
    : 'Snowflake private key is required.'
}

export interface Confirmations {
  repoint: boolean
  widen: boolean
}

export type SfRefusal = { kind: 'repoint' | 'widen'; text: string }

interface RepointDetail {
  error?: unknown
  affected_tables?: unknown
  source?: unknown
  changes?: unknown
  sample_tables?: unknown
}

export function connectionRefusal(error: unknown, source: string): SfRefusal | null {
  if (!(error instanceof ApiError) || error.status !== 409) return null
  const widen = widenTables(error)
  if (widen)
    return {
      kind: 'widen',
      text: refusalText(error, `This change widens access to ${source} tables.`),
    }
  const detail = error.detail as RepointDetail | undefined
  if (detail?.error !== 'connection_change_affects_registrations') return null
  const n = typeof detail.affected_tables === 'number' ? detail.affected_tables : 0
  const changes = Array.isArray(detail.changes)
    ? detail.changes
        .map((c: { field?: unknown; before?: unknown; after?: unknown }) =>
          typeof c?.field === 'string'
            ? `${c.field}: ${JSON.stringify(c.before)} → ${JSON.stringify(c.after)}`
            : '',
        )
        .filter(Boolean)
    : []
  const sample = Array.isArray(detail.sample_tables) ? detail.sample_tables.map(String) : []
  const parts = [
    `${pluralize(n, 'registered table resolves', 'registered tables resolve')} against the current ${source} connection.`,
    changes.length > 0 ? `Changing ${changes.join('; ')}.` : '',
    sample.length > 0 ? `For example: ${sample.join(', ')}${sample.length < n ? ', …' : ''}.` : '',
    'They keep naming the old database or schema and stop resolving after this change: re-register them, or make sure the new upstream carries the same names.',
  ]
  return { kind: 'repoint', text: parts.filter(Boolean).join(' ') }
}

export interface SnowflakeClient {
  updateConnection: (
    id: string,
    body: { config?: Record<string, unknown> },
    confirm?: Partial<Confirmations>,
  ) => Promise<SourceConnection>
  createDefaultConnection: (
    sourceType: string,
    name: string,
    config: Record<string, unknown>,
    confirm?: Partial<Confirmations>,
  ) => Promise<SourceConnection>
  storeSecret: (
    id: string,
    value: string,
    kind: 'storage' | 'master' | 'passphrase',
  ) => Promise<void>
}

export const sfRefusal = (error: unknown) => connectionRefusal(error, 'Snowflake')

export class ConnectionSaveError extends Error {
  constructor(
    message: string,
    readonly refusal: SfRefusal | null = null,
    readonly connectionId: string | null = null,
  ) {
    super(message)
    this.name = 'ConnectionSaveError'
  }
}

const detailOf = (error: unknown) => (error instanceof Error ? error.message : String(error))

export async function saveSnowflake(
  client: SnowflakeClient,
  form: SfForm,
  row: SourceConnection | undefined,
  confirm: Confirmations,
): Promise<string> {
  const config = {
    account: form.account.trim(),
    user: form.user.trim(),
    database: form.database.trim(),
    warehouse: form.warehouse.trim(),
    role: form.role.trim(),
    auth_type: form.authType,
  }
  let id: string
  try {
    id = row
      ? (await client.updateConnection(row.id, { config }, confirm)).id
      : (await client.createDefaultConnection('snowflake', 'snowflake', config, confirm)).id
  } catch (error) {
    const refusal = sfRefusal(error)
    throw new ConnectionSaveError(
      refusal ? refusal.text : `Could not save Snowflake settings: ${detailOf(error)}`,
      refusal,
    )
  }
  const previous = storedAuth(row)
  const switched = previous !== null && previous !== form.authType
  const writes: { value: string; kind: 'storage' | 'passphrase'; label: string }[] = []
  if (form.authType === 'password' && form.password.trim())
    writes.push({ value: form.password, kind: 'storage', label: 'password' })
  if (form.authType === 'key_pair' && (form.privateKey.trim() || form.passphrase.trim())) {
    writes.push({ value: form.passphrase, kind: 'passphrase', label: 'passphrase' })
    if (form.privateKey.trim())
      writes.push({ value: form.privateKey, kind: 'storage', label: AUTH_WORD.key_pair })
  }
  for (const [index, write] of writes.entries()) {
    try {
      await client.storeSecret(id, write.value, write.kind)
    } catch (error) {
      const after = index > 0 ? ` after the ${writes[0]?.label ?? 'first secret'} was stored` : ''
      let message = `Could not save Snowflake settings: the ${write.label} was not saved${after} (${detailOf(error)}).`
      if (write.kind === 'storage' && index > 0)
        message +=
          ' The stored key now pairs with the new passphrase, so Snowflake cannot read it until the key is saved: save the key again with its passphrase.'
      if (switched && previous) {
        const restored = await client
          .updateConnection(id, { config: { ...config, auth_type: previous } }, { repoint: true })
          .then(
            () => null,
            (rollback: unknown) => detailOf(rollback),
          )
        message += restored
          ? ` Could not restore authentication to ${AUTH_WORD[previous]} either (${restored}); set it again before anything syncs.`
          : ` Authentication is back to the stored ${AUTH_WORD[previous]}.`
      }
      throw new ConnectionSaveError(message)
    }
  }
  return id
}

export interface SemanticClient {
  list: () => Promise<{ id: string; kind: string; adapter?: string | null; config?: unknown }[]>
  create: (body: {
    kind: string
    name: string
    adapter: string
    config: Record<string, unknown>
    enabled: boolean
  }) => Promise<{ id: string }>
  update: (id: string, body: { config: Record<string, unknown> }) => Promise<unknown>
  sync: (id: string) => Promise<{ invalid?: unknown[] | null; models_written?: number | null }>
}

export interface SemanticNote {
  tone: 'neutral' | 'warn'
  text: string
}

export async function connectSemantic(
  client: SemanticClient,
  adapter: string,
  label: string,
  connectionId: string,
): Promise<SemanticNote> {
  try {
    const existing = (await client.list()).find(
      (s) => s.kind === 'connection' && s.adapter === adapter,
    )
    let sourceId = existing?.id
    if (!sourceId) {
      sourceId = (
        await client.create({
          kind: 'connection',
          name: label,
          adapter,
          config: { connection_id: connectionId },
          enabled: true,
        })
      ).id
    } else {
      const config = (existing?.config ?? {}) as Record<string, unknown>
      if (config.connection_id !== connectionId)
        await client.update(sourceId, { config: { ...config, connection_id: connectionId } })
    }
    const report = await client.sync(sourceId)
    const invalid = report.invalid?.length ?? 0
    if (invalid > 0)
      return {
        tone: 'warn',
        text: `Semantic layer: synced with ${pluralize(invalid, 'document')} skipped — see Semantic sources.`,
      }
    const written = report.models_written ?? 0
    return {
      tone: 'neutral',
      text: `Semantic layer enabled — ${pluralize(written, 'model')} imported.`,
    }
  } catch (error) {
    return {
      tone: 'warn',
      text: `Semantic layer sync failed (${detailOf(error)}) — set it up later on the Semantic sources page.`,
    }
  }
}

const SCHEMA_PREFIX = 'schema:'
const TABLE_PREFIX = 'sf:'

export const isSchemaKey = (key: string) => key.startsWith(SCHEMA_PREFIX)
const schemaKey = (name: string) => `${SCHEMA_PREFIX}${name}`
export const sfTableKey = (schema: string, table: string) =>
  `${TABLE_PREFIX}${schema.trim()}.${table.trim()}`

export interface SfPick {
  key: string
  schema: string
  table: string
  mode: SfMode
}

const tablesText = (n: number) => pluralize(n, 'table')

export function schemaNodes(listing: SourceTablesListing): TreeNode[] {
  return listing.schemas.map((s) => ({
    id: schemaKey(s.name),
    name: s.name,
    branch: true,
    selectable: s.tables.length > 0,
    meta: tablesText(s.tables.length),
  }))
}

function tableNode(schema: string, table: { name: string; table_type: string }): TreeNode {
  return {
    id: sfTableKey(schema, table.name),
    name: table.name,
    meta: table.table_type === 'VIEW' ? 'View' : undefined,
  }
}

export function sfTableNodes(listing: SourceTablesListing, schemaNodeId: string): TreeNode[] {
  const schema = listing.schemas.find((s) => schemaKey(s.name) === schemaNodeId)
  return schema ? schema.tables.map((t) => tableNode(schema.name, t)) : []
}

export function searchSfTables(listing: SourceTablesListing, term: string, within?: string) {
  const schemas = within
    ? listing.schemas.filter((s) => schemaKey(s.name) === within)
    : listing.schemas
  return schemas.flatMap((schema) => {
    const schemaHit = matchesAllTerms(schema.name, term)
    return schema.tables
      .filter((t) => schemaHit || matchesAllTerms(t.name, term))
      .map((t) => ({ node: tableNode(schema.name, t), path: `${schema.name} / ${t.name}` }))
  })
}

export function sfPickFor(listing: SourceTablesListing, key: string): SfPick | undefined {
  for (const schema of listing.schemas)
    for (const table of schema.tables)
      if (sfTableKey(schema.name, table.name) === key)
        return { key, schema: schema.name, table: table.name, mode: 'remote' }
  return undefined
}

export function toggleSchema(
  listing: SourceTablesListing,
  schemaNodeId: string,
  picks: ReadonlyMap<string, SfPick>,
  on: boolean,
): Map<string, SfPick> {
  const next = new Map(picks)
  const schema = listing.schemas.find((s) => schemaKey(s.name) === schemaNodeId)
  if (!schema) return next
  for (const table of schema.tables) {
    const key = sfTableKey(schema.name, table.name)
    if (!on) next.delete(key)
    else if (!next.has(key))
      next.set(key, { key, schema: schema.name, table: table.name, mode: 'remote' })
  }
  return next
}

export function sfSelectedKeys(
  listing: SourceTablesListing | undefined,
  picks: ReadonlyMap<string, SfPick>,
): Set<string> {
  const keys = new Set(picks.keys())
  for (const schema of listing?.schemas ?? []) {
    const tableKeys = schema.tables.map((t) => sfTableKey(schema.name, t.name))
    if (tableKeys.length > 0 && tableKeys.every((k) => picks.has(k)))
      keys.add(schemaKey(schema.name))
  }
  return keys
}

export interface SfRow {
  key: string
  schema: string
  table: string
  mode: string
}

export interface SfRowsCheck {
  ready: SfPick[]
  problem: string | null
}

export function checkSfRows(
  picks: ReadonlyMap<string, SfPick>,
  rows: readonly SfRow[],
): SfRowsCheck {
  const filled = rows.filter((r) => r.schema.trim() || r.table.trim())
  const half = filled.find((r) => !r.schema.trim() || !r.table.trim())
  if (half)
    return {
      ready: [],
      problem: `“${half.schema.trim() || half.table.trim()}” needs both a schema and a table.`,
    }
  const ready = new Map<string, SfPick>(picks)
  for (const r of filled) {
    const key = sfTableKey(r.schema, r.table)
    if (!ready.has(key))
      ready.set(key, {
        key,
        schema: r.schema.trim(),
        table: r.table.trim(),
        mode: r.mode === 'materialized' ? 'materialized' : 'remote',
      })
  }
  const names = new Map<string, SfPick>()
  for (const pick of ready.values()) {
    const name = sfTableName(pick.schema, pick.table)
    const other = names.get(name)
    if (other)
      return {
        ready: [],
        problem: `${other.schema}.${other.table} and ${pick.schema}.${pick.table} would both be registered as “${name}”. Register one of them from Tables with another name.`,
      }
    names.set(name, pick)
  }
  return { ready: [...ready.values()], problem: null }
}

export function sfTableName(schema: string, table: string): string {
  const id = `${schema}_${table}`
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, '_')
    .replace(/^_+|_+$/g, '')
  if (!id) return 'sf_table'
  return /^[0-9]/.test(id) ? `_${id}` : id
}

export function sfRegisterBody(pick: SfPick): RegisterTableBody {
  return {
    name: sfTableName(pick.schema, pick.table),
    source_type: 'snowflake',
    bucket: pick.schema,
    source_table: pick.table,
    query_mode: pick.mode,
    description: 'Added via the Data sources wizard',
    defer_rebuild: false,
    profile_after_sync: false,
    server_only: false,
    sync_strategy: 'full_refresh',
  }
}
