import { matchesAllTerms } from '../../patterns/quickFilter'
import type { TreeNode } from '../../patterns/TreePicker'
import { MODE_LABELS } from '../admin-tables/model'
import type { ConnectionTables, RegisterTableBody } from './types'
import { pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'

export type QueryMode = 'materialized' | 'local' | 'remote'

export const QUERY_MODES: readonly { value: QueryMode; label: string }[] = (
  ['materialized', 'local', 'remote'] as const
).map((value) => ({ value, label: MODE_LABELS[value] ?? value }))

export interface TablePick {
  key: string
  bucket: string
  table: string
  label: string
  name: string
  mode: QueryMode
  taken?: boolean
}

type Bucket = ConnectionTables['buckets'][number]

interface TableEntry {
  key: string
  sourceTable: string
  label: string
  rows?: number | null
}

const BUCKET_PREFIX = 'bucket:'

export const bucketKey = (bucket: Bucket) => `${BUCKET_PREFIX}${bucket.id}`
export const isBucketKey = (key: string) => key.startsWith(BUCKET_PREFIX)

function entries(bucket: Bucket): TableEntry[] {
  const prefix = `${bucket.id}.`
  return bucket.tables.flatMap((t) => {
    const sourceTable = t.id?.startsWith(prefix) ? t.id.slice(prefix.length) : (t.name ?? '')
    if (!sourceTable) return []
    return [
      {
        key: t.id || `${prefix}${sourceTable}`,
        sourceTable,
        label: t.name || sourceTable,
        rows: t.rows,
      },
    ]
  })
}

export const registryId = (name: string) => name.trim().toLowerCase().replace(/ /g, '_')

export function passesRegisterCheck(name: string): boolean {
  return /^[a-z_][a-z0-9_]*$/.test(registryId(name))
}

export function suggestName(raw: string): string {
  const id = raw
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
  return /^[0-9]/.test(id) ? `_${id}` : id
}

function rowsText(rows: number | null | undefined): string | undefined {
  return typeof rows === 'number' ? `${formatNumber(rows)} rows` : undefined
}

export function bucketNodes(listing: ConnectionTables): TreeNode[] {
  return listing.buckets.map((b) => {
    const count = entries(b).length
    return {
      id: bucketKey(b),
      name: b.name || b.id,
      branch: true,
      selectable: count > 0,
      meta: [b.stage, pluralize(count, 'table')].filter(Boolean).join(' · '),
    }
  })
}

export function tableNodes(listing: ConnectionTables, bucketNodeId: string): TreeNode[] {
  const bucket = listing.buckets.find((b) => bucketKey(b) === bucketNodeId)
  if (!bucket) return []
  return entries(bucket).map((e) => ({ id: e.key, name: e.label, meta: rowsText(e.rows) }))
}

export function searchTables(listing: ConnectionTables, term: string, within?: string) {
  const buckets = within ? listing.buckets.filter((b) => bucketKey(b) === within) : listing.buckets
  return buckets.flatMap((bucket) => {
    const label = bucket.name || bucket.id
    const bucketHit = matchesAllTerms([label, bucket.id], term)
    return tableNodes(listing, bucketKey(bucket))
      .filter((node) => bucketHit || matchesAllTerms(node.name, term))
      .map((node) => ({ node, path: `${label} / ${node.name}` }))
  })
}

function pickOf(bucket: Bucket, entry: TableEntry): TablePick {
  return {
    key: entry.key,
    bucket: bucket.id,
    table: entry.sourceTable,
    label: entry.label,
    name: passesRegisterCheck(entry.label) ? entry.label : suggestName(entry.label),
    mode: 'materialized',
  }
}

export function pickFor(listing: ConnectionTables, key: string): TablePick | undefined {
  for (const bucket of listing.buckets) {
    const entry = entries(bucket).find((e) => e.key === key)
    if (entry) return pickOf(bucket, entry)
  }
  return undefined
}

export function toggleBucket(
  listing: ConnectionTables,
  bucketNodeId: string,
  picks: ReadonlyMap<string, TablePick>,
  on: boolean,
): Map<string, TablePick> {
  const next = new Map(picks)
  const bucket = listing.buckets.find((b) => bucketKey(b) === bucketNodeId)
  if (!bucket) return next
  for (const entry of entries(bucket)) {
    if (!on) next.delete(entry.key)
    else if (!next.has(entry.key)) next.set(entry.key, pickOf(bucket, entry))
  }
  return next
}

export function selectedKeys(
  listing: ConnectionTables | undefined,
  picks: ReadonlyMap<string, TablePick>,
): Set<string> {
  const keys = new Set(picks.keys())
  for (const bucket of listing?.buckets ?? []) {
    const tableKeys = entries(bucket).map((e) => e.key)
    if (tableKeys.length > 0 && tableKeys.every((k) => picks.has(k))) keys.add(bucketKey(bucket))
  }
  return keys
}

export function registerBody(pick: TablePick, connectionId: string): RegisterTableBody {
  return {
    name: pick.name.trim(),
    source_type: 'keboola',
    bucket: pick.bucket,
    source_table: pick.table,
    query_mode: pick.mode,
    connection_id: connectionId,
    description: 'Added via the Data sources wizard',
    defer_rebuild: false,
    profile_after_sync: true,
    server_only: false,
    sync_strategy: 'full_refresh',
  }
}
