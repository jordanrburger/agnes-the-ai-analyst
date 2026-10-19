import { matchesAllTerms } from '../../patterns/quickFilter'
import type { TreeNode } from '../../patterns/TreePicker'
import { MODE_LABELS } from '../admin-tables/model'
import type { ConnectionTables, RegisterTableBody } from './types'

export type QueryMode = 'materialized' | 'local' | 'remote'

export const QUERY_MODES: readonly { value: QueryMode; label: string }[] = (
  ['materialized', 'local', 'remote'] as const
).map((value) => ({ value, label: MODE_LABELS[value] ?? value }))

export interface TablePick {
  key: string
  bucket: string
  table: string
  name: string
  mode: QueryMode
}

type Bucket = ConnectionTables['buckets'][number]

const BUCKET_PREFIX = 'bucket:'

export const bucketKey = (bucket: Bucket) => `${BUCKET_PREFIX}${bucket.id}`
export const tableKey = (bucket: Bucket, table: string) => `${bucket.id}/${table}`
export const isBucketKey = (key: string) => key.startsWith(BUCKET_PREFIX)

export function passesRegisterCheck(name: string): boolean {
  return /^[a-z_][a-z0-9_]*$/.test(name.trim().toLowerCase().replace(/ /g, '_'))
}

export function suggestName(raw: string): string {
  const id = raw
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '_')
    .replace(/^_+|_+$/g, '')
  return /^[0-9]/.test(id) ? `_${id}` : id
}

function rowsText(rows: number | null | undefined): string | undefined {
  return typeof rows === 'number' ? `${rows.toLocaleString('en-US')} rows` : undefined
}

const tableNames = (bucket: Bucket) => bucket.tables.flatMap((t) => (t.name ? [t.name] : []))

export function bucketNodes(listing: ConnectionTables): TreeNode[] {
  return listing.buckets.map((b) => {
    const count = tableNames(b).length
    return {
      id: bucketKey(b),
      name: b.name || b.id,
      branch: true,
      selectable: count > 0,
      meta: [b.stage, `${count} ${count === 1 ? 'table' : 'tables'}`].filter(Boolean).join(' · '),
    }
  })
}

export function tableNodes(listing: ConnectionTables, bucketNodeId: string): TreeNode[] {
  const bucket = listing.buckets.find((b) => bucketKey(b) === bucketNodeId)
  if (!bucket) return []
  return bucket.tables.flatMap((t) =>
    t.name ? [{ id: tableKey(bucket, t.name), name: t.name, meta: rowsText(t.rows) }] : [],
  )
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

export function newPick(bucket: string, table: string): TablePick {
  return {
    key: `${bucket}/${table}`,
    bucket,
    table,
    name: passesRegisterCheck(table) ? table : suggestName(table),
    mode: 'materialized',
  }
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
  for (const table of tableNames(bucket)) {
    const key = tableKey(bucket, table)
    if (!on) next.delete(key)
    else if (!next.has(key)) next.set(key, newPick(bucket.id, table))
  }
  return next
}

export function selectedKeys(
  listing: ConnectionTables | undefined,
  picks: ReadonlyMap<string, TablePick>,
): Set<string> {
  const keys = new Set(picks.keys())
  for (const bucket of listing?.buckets ?? []) {
    const names = tableNames(bucket)
    if (names.length > 0 && names.every((t) => picks.has(tableKey(bucket, t))))
      keys.add(bucketKey(bucket))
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
