import type { DisplayChoice, Facet } from '../../patterns'
import type { RegistryRow, TableRow, TablesOverview } from './types'
import { pluralize } from '../../patterns/pluralize'

export const NO_PACKAGE = 'In no package'

export const MODE_LABELS: Record<string, string> = {
  local: 'Synced copy',
  remote: 'Live query',
  materialized: 'Saved query',
  internal: 'Internal',
  server_only: 'Server only',
}

export function modeLabel(row: RegistryRow): string {
  if (row.source_type === 'internal') return 'Internal'
  if (row.server_only === true) return 'Server only'
  const mode = row.query_mode ?? 'local'
  return MODE_LABELS[mode] ?? mode
}

export function enforcementNote(row: RegistryRow): string | null {
  const mode = row.effective_enforcement_mode
  if (row.source_type !== 'bigquery' || !mode) return null
  const label = mode === 'passthrough' ? 'Reads as each person' : 'Reads as the service identity'
  return row.enforcement_mode ? label + ' · set on table' : label
}

export function toTableRows(rows: RegistryRow[], overview: TablesOverview | undefined): TableRow[] {
  const projects = overview?.source_connections ?? {}
  const delivery = overview?.delivery ?? {}
  return rows
    .map((row) => ({
      row,
      id: row.id,
      name: row.name || row.id,
      internal: row.source_type === 'internal',
      project: row.connection_id ? (projects[row.connection_id] ?? row.connection_id) : '',
      delivery: delivery[row.id],
    }))
    .sort((a, b) =>
      a.internal !== b.internal ? (a.internal ? 1 : -1) : a.name.localeCompare(b.name),
    )
}

export function packageNames(t: TableRow): string[] {
  return (t.delivery?.packages ?? []).map((p) => p.name || p.id)
}

export function searchText(t: TableRow): string[] {
  return [t.name, t.row.source_type ?? '', t.row.bucket ?? '', t.project, ...packageNames(t)]
}

export function reachText(t: TableRow): { text: string; alarm: boolean } {
  const d = t.delivery
  if (!d || d.packages.length === 0) return { text: 'Nobody', alarm: false }
  if (d.people === -1) return { text: 'Everyone', alarm: false }
  if (d.people === 0) return { text: 'Nobody', alarm: true }
  const count = pluralize(d.people, 'person', 'people')
  return { text: d.packages.length > 1 ? `at least ${count}` : count, alarm: false }
}

function reachRank(t: TableRow): number {
  if (t.internal) return -1
  const people = t.delivery?.packages.length ? t.delivery.people : 0
  return people === -1 ? 1e9 : people
}

export const SORTS: readonly DisplayChoice[] = [
  { value: 'name', label: 'Name A–Z' },
  { value: 'name-desc', label: 'Name Z–A' },
  { value: 'source', label: 'Source' },
  { value: 'package', label: 'Data package' },
  { value: 'reach-desc', label: 'Reach: most people' },
  { value: 'reach', label: 'Reach: fewest people' },
  { value: 'synced-desc', label: 'Last synced: newest' },
  { value: 'synced', label: 'Last synced: oldest' },
]

export const DEFAULT_SORT = 'name'

function syncedAt(t: TableRow): number {
  const at = t.row.last_sync && t.row.query_mode !== 'remote' ? Date.parse(t.row.last_sync) : NaN
  return Number.isNaN(at) ? 0 : at
}

function byName(a: TableRow, b: TableRow) {
  return a.name.localeCompare(b.name)
}

function firstPackage(t: TableRow): string | null {
  return packageNames(t)[0] ?? null
}

const COMPARE: Record<string, (a: TableRow, b: TableRow) => number> = {
  name: byName,
  'name-desc': (a, b) => byName(b, a),
  source: (a, b) =>
    (a.row.source_type ?? '').localeCompare(b.row.source_type ?? '') || byName(a, b),
  package: (a, b) => {
    const pa = firstPackage(a)
    const pb = firstPackage(b)
    if (pa === pb) return byName(a, b)
    if (pa === null) return 1
    if (pb === null) return -1
    return pa.localeCompare(pb)
  },
  'reach-desc': (a, b) => reachRank(b) - reachRank(a) || byName(a, b),
  reach: (a, b) => reachRank(a) - reachRank(b) || byName(a, b),
  'synced-desc': (a, b) => syncedAt(b) - syncedAt(a) || byName(a, b),
  synced: (a, b) => syncedAt(a) - syncedAt(b) || byName(a, b),
}

export function sortRows(rows: TableRow[], sort: string): TableRow[] {
  const compare = COMPARE[sort] ?? byName
  const internal = rows.filter((t) => t.internal)
  return [...rows.filter((t) => !t.internal).sort(compare), ...internal]
}

export const TABLE_FACETS: Facet<TableRow>[] = [
  { key: 'source', label: 'Source', values: (t) => (t.row.source_type ? [t.row.source_type] : []) },
  { key: 'project', label: 'Project', values: (t) => (t.project ? [t.project] : []) },
  { key: 'mode', label: 'Mode', values: (t) => [modeLabel(t.row)] },
  {
    key: 'package',
    label: 'Data package',
    multi: true,
    values: (t) => {
      const names = packageNames(t)
      return names.length > 0 ? names : t.internal ? [] : [NO_PACKAGE]
    },
  },
]

export function keboolaDisconnected(
  rows: TableRow[],
  overview: TablesOverview | undefined,
): number {
  if (!overview || overview.connected_source_types.includes('keboola')) return 0
  return rows.filter((t) => t.row.source_type === 'keboola').length
}

export function refreshNudgeRows(rows: TableRow[]): TableRow[] {
  return rows.filter(
    (t) =>
      t.row.source_type === 'keboola' &&
      (t.row.query_mode === 'local' || t.row.query_mode === 'materialized' || !t.row.query_mode) &&
      !t.row.sync_schedule,
  )
}

export function policyEligible(row: RegistryRow): boolean {
  return row.query_mode === 'remote' || row.server_only === true
}

export const UNKNOWN_GROUP_FIX =
  "Nobody is in a group that does not exist, so that audience gets no rows. Use the group's key, not its display name: for a group from Okta, okta: plus its Okta group ID."

export function unknownGroupPolicies(
  rows: TableRow[],
): { id: string; table: string; groups: string[] }[] {
  return rows.flatMap((t) =>
    t.row.policy_unknown_groups && t.row.policy_unknown_groups.length > 0
      ? [{ id: t.row.id, table: t.name, groups: t.row.policy_unknown_groups }]
      : [],
  )
}
