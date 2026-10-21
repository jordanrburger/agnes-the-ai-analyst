import type { Facet, IndexOrdering } from '../../patterns'
import type { ChatFacetOption, ChatRow, ChatsList, ChatView } from './types'

export const VIEWS: { id: ChatView; label: string; empty: string }[] = [
  { id: 'active', label: 'Active', empty: 'No active conversations.' },
  { id: 'pinned', label: 'Pinned', empty: 'Nothing pinned. Pin a chat you keep coming back to.' },
  { id: 'shared', label: 'Shared', empty: 'No shared conversations.' },
  { id: 'archived', label: 'Archived', empty: 'Nothing archived.' },
  { id: 'all', label: 'All', empty: 'No conversations yet.' },
]

export function inView(row: ChatRow, view: ChatView): boolean {
  switch (view) {
    case 'all':
      return true
    case 'archived':
      return row.archived
    case 'pinned':
      return row.pinned && !row.archived
    case 'shared':
      return row.shared && !row.archived
    default:
      return !row.archived
  }
}

export function viewCounts(rows: ChatRow[]): Record<ChatView, number> {
  const counts = { active: 0, pinned: 0, shared: 0, archived: 0, all: 0 }
  for (const row of rows) for (const v of VIEWS) if (inView(row, v.id)) counts[v.id] += 1
  return counts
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

export const chatSearchText = (row: ChatRow): string => row.search

function compare(a: string, b: string): number {
  return a.localeCompare(b, undefined, { sensitivity: 'base' })
}

const pinnedFirst =
  (order: (a: ChatRow, b: ChatRow) => number) =>
  (a: ChatRow, b: ChatRow): number =>
    Number(b.pinned) - Number(a.pinned) || order(a, b)

const byUpdated = (a: ChatRow, b: ChatRow) => compare(a.updated_iso, b.updated_iso)

export const ORDERINGS: IndexOrdering<ChatRow>[] = [
  { id: 'recent', label: 'Recent activity', compare: pinnedFirst((a, b) => byUpdated(b, a)) },
  { id: 'oldest', label: 'Oldest activity', compare: pinnedFirst(byUpdated) },
  { id: 'name', label: 'Name', compare: pinnedFirst((a, b) => compare(a.title, b.title)) },
  {
    id: 'agent',
    label: 'Agent',
    compare: pinnedFirst((a, b) => compare(a.agent_label, b.agent_label) || byUpdated(b, a)),
  },
]
