import type { ExclusiveFacet, Facet, FacetSelection } from '../../patterns'
import type { ChatFacetOption, ChatRow, ChatsList, ChatSort, ChatStatus } from './types'

export const SORT_OPTIONS: { value: ChatSort; label: string }[] = [
  { value: 'updated_desc', label: 'Recent activity' },
  { value: 'updated_asc', label: 'Oldest activity' },
  { value: 'name_asc', label: 'Name A–Z' },
  { value: 'name_desc', label: 'Name Z–A' },
  { value: 'agent_asc', label: 'Agent A–Z' },
  { value: 'agent_desc', label: 'Agent Z–A' },
]

export function statusFacet(counts: ChatsList['counts'] | undefined): ExclusiveFacet {
  return {
    key: 'status',
    label: 'Show',
    defaultValue: 'active',
    options: [
      { value: 'active', label: 'Active', count: counts?.active },
      { value: 'archived', label: 'Archived', count: counts?.archived },
      { value: 'all', label: 'All', count: counts?.all },
    ],
  }
}

function optionFacet(
  key: 'agent' | 'surface',
  label: string,
  options: ChatFacetOption[],
  value: (row: ChatRow) => string,
): Facet<ChatRow> {
  const labels = new Map(options.map((o) => [o.key, o.label]))
  const shown = options.map((o) => o.label)
  return {
    key,
    label,
    values: (row) => [labels.get(value(row)) ?? value(row)],
    options: shown,
    order: shown,
  }
}

export function chatFacets(list: ChatsList | undefined): Facet<ChatRow>[] {
  if (!list) return []
  const facets: Facet<ChatRow>[] = []
  if (list.agent_options.length > 1)
    facets.push(optionFacet('agent', 'Agent', list.agent_options, (r) => r.agent_key))
  if (list.surface_options.length > 1)
    facets.push(optionFacet('surface', 'Source', list.surface_options, (r) => r.surface))
  return facets
}

export function inStatus(row: ChatRow, status: ChatStatus): boolean {
  if (status === 'all') return true
  return status === 'archived' ? row.archived : !row.archived
}

export function matchesFacets(
  row: ChatRow,
  facets: Facet<ChatRow>[],
  selection: FacetSelection,
): boolean {
  return facets.every((f) => {
    const chosen = selection[f.key] ?? []
    return chosen.length === 0 || f.values(row).some((v) => chosen.includes(v))
  })
}

export function matchesSearch(row: ChatRow, term: string): boolean {
  const t = term.trim().toLowerCase()
  return t === '' || row.search.toLowerCase().includes(t)
}

function compare(a: string, b: string): number {
  return a.localeCompare(b, undefined, { sensitivity: 'base' })
}

export function sortChats(rows: ChatRow[], sort: ChatSort): ChatRow[] {
  const sorted = [...rows]
  const byUpdated = (a: ChatRow, b: ChatRow) => compare(a.updated_iso, b.updated_iso)
  const order: Record<ChatSort, (a: ChatRow, b: ChatRow) => number> = {
    updated_desc: (a, b) => byUpdated(b, a),
    updated_asc: byUpdated,
    name_asc: (a, b) => compare(a.title, b.title),
    name_desc: (a, b) => compare(b.title, a.title),
    agent_asc: (a, b) => compare(a.agent_label, b.agent_label) || byUpdated(b, a),
    agent_desc: (a, b) => compare(b.agent_label, a.agent_label) || byUpdated(b, a),
  }
  return sorted.sort((a, b) => Number(b.pinned) - Number(a.pinned) || order[sort](a, b))
}

export function relativeTime(iso: string, now: Date = new Date()): string {
  const then = new Date(iso)
  if (isNaN(then.getTime())) return ''
  const seconds = Math.max(0, Math.round((now.getTime() - then.getTime()) / 1000))
  if (seconds < 60) return 'just now'
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} min ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} h ago`
  const days = Math.floor(hours / 24)
  if (days < 7) return days === 1 ? 'yesterday' : `${days} days ago`
  return then.toLocaleDateString('en', { day: 'numeric', month: 'short', year: 'numeric' })
}
