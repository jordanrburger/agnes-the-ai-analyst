import { ORDER_LABELS, type Facet, type FacetSelection, type IndexOrdering } from '../../patterns'
import type {
  IssueCreatedWindow,
  IssueQueueFacets,
  IssueQueueFilters,
  IssueQueueOrder,
} from './api'
import { issueStatus, type IssueViewer } from './columns'
import type { IssueQueueRow } from './types'

export type IssueFilterKey = 'team' | 'category' | 'reporter' | 'parked' | 'created'

export const ISSUE_ORDERINGS: readonly IndexOrdering<IssueQueueRow>[] = [
  { id: 'activity', label: ORDER_LABELS.activity },
  { id: 'created', label: ORDER_LABELS.created },
]

const ISSUE_STATUSES = ['open', 'awaiting_customer', 'resolved']

const DEFAULT_STATUSES = ['open', 'awaiting_customer']

const ALL_STATUSES = 'all'

const ACTIVE_STATUSES = 'active'

const CREATED_LABELS: Readonly<Record<IssueCreatedWindow, string>> = {
  '7d': 'Last 7 days',
  '30d': 'Last 30 days',
  '90d': 'Last 90 days',
  '365d': 'Last 12 months',
}

const CREATED_WINDOWS = Object.keys(CREATED_LABELS) as IssueCreatedWindow[]

const WAITING_TEAM = '~triage'

const NO_TEAM = '~none'

const NO_CATEGORY = '~none'

const FACET_LABELS: Readonly<Record<IssueFilterKey, string>> = {
  team: 'Team',
  category: 'Category',
  reporter: 'Reporter',
  parked: 'Parked',
  created: 'Created',
}

export const STAFF_ISSUE_FILTERS: readonly IssueFilterKey[] = [
  'team',
  'category',
  'reporter',
  'parked',
  'created',
]

export function statusSelection(status: string | undefined): string[] {
  if (status === undefined) return [...DEFAULT_STATUSES]
  if (status === ALL_STATUSES) return []
  const named = status.split(',')
  return ISSUE_STATUSES.filter((value) => named.includes(value))
}

export function statusRequest(status: string | undefined): string[] {
  return status === undefined ? [ACTIVE_STATUSES] : statusSelection(status)
}

export function statusParam(values: readonly string[] | undefined): string | undefined {
  const picked = ISSUE_STATUSES.filter((value) => values?.includes(value))
  if (picked.length === 0) return ALL_STATUSES
  return picked.join() === DEFAULT_STATUSES.join() ? undefined : picked.join(',')
}

export function readStatusParam(raw: unknown): string | undefined {
  if (raw === ALL_STATUSES) return ALL_STATUSES
  if (typeof raw !== 'string') return undefined
  const picked = statusSelection(raw)
  return picked.length > 0 ? statusParam(picked) : undefined
}

export const queueOrder = (order: string | undefined): IssueQueueOrder =>
  order === 'created' ? 'created' : 'activity'

export function keptFilters(
  f: FacetSelection | undefined,
  keys: readonly IssueFilterKey[],
): Record<string, string[]> | undefined {
  const kept = Object.entries(f ?? {}).filter(
    ([key, values]) => keys.includes(key as IssueFilterKey) && values.length > 0,
  )
  return kept.length > 0 ? Object.fromEntries(kept.map(([k, v]) => [k, [...v]])) : undefined
}

export function queueFilters(
  f: FacetSelection | undefined,
  keys: readonly IssueFilterKey[],
): IssueQueueFilters {
  const kept = keptFilters(f, keys) ?? {}
  const created = kept.created?.[0]
  return {
    team: kept.team,
    category: kept.category,
    reporter: kept.reporter,
    parked: (kept.parked?.length ?? 0) > 0,
    created: CREATED_WINDOWS.find((window) => window === created),
  }
}

export function availableFilters(
  keys: readonly IssueFilterKey[],
  facets: IssueQueueFacets | undefined,
): readonly IssueFilterKey[] {
  return facets ? keys.filter((key) => facets[key] !== undefined) : keys
}

export function narrowedBeyondStatus(
  q: string | undefined,
  filters: IssueQueueFilters,
  statuses: readonly string[],
  facets: IssueQueueFacets | undefined,
): boolean {
  const filtered =
    Boolean(q) ||
    Boolean(filters.team?.length) ||
    Boolean(filters.category?.length) ||
    Boolean(filters.reporter?.length) ||
    filters.parked === true ||
    filters.created !== undefined
  if (filtered) return true
  if (statuses.length === 0) return false
  return (facets?.status ?? []).some((item) => item.count > 0)
}

function countsOf(facets: IssueQueueFacets | undefined, key: string): Record<string, number> {
  return Object.fromEntries((facets?.[key] ?? []).map((item) => [item.value, item.count]))
}

export type IssueFacetLabels = Map<string, string>

const labelKey = (key: string, value: string) => `${key}\u0000${value}`

export function rememberLabels(seen: IssueFacetLabels, facets: IssueQueueFacets | undefined) {
  for (const [key, items] of Object.entries(facets ?? {}))
    for (const item of items) if (item.label) seen.set(labelKey(key, item.value), item.label)
}

function facetFor(
  key: IssueFilterKey,
  facets: IssueQueueFacets | undefined,
  seen: IssueFacetLabels,
): Facet<IssueQueueRow> {
  const base = { key, label: FACET_LABELS[key], values: () => [], counts: countsOf(facets, key) }
  if (key === 'created')
    return {
      ...base,
      options: CREATED_WINDOWS,
      order: CREATED_WINDOWS,
      single: true,
      display: (v) => CREATED_LABELS[v as IssueCreatedWindow] ?? v,
    }
  if (key === 'parked')
    return { ...base, toggle: true, description: 'The send to the support tracker failed.' }
  return {
    ...base,
    ...(key === 'team' ? { order: [WAITING_TEAM, NO_TEAM] } : {}),
    ...(key === 'category' ? { order: [NO_CATEGORY] } : {}),
    ...(key === 'reporter' ? {} : { countsCover: true }),
    display: (v) => seen.get(labelKey(key, v)) ?? v,
  }
}

export function issueFacets(
  facets: IssueQueueFacets | undefined,
  keys: readonly IssueFilterKey[],
  selection: FacetSelection,
  seen: IssueFacetLabels,
  viewer: IssueViewer,
): Facet<IssueQueueRow>[] {
  const status: Facet<IssueQueueRow> = {
    key: 'status',
    label: 'Status',
    values: (row) => [row.status],
    order: ISSUE_STATUSES,
    counts: countsOf(facets, 'status'),
    countsCover: true,
    display: (v) =>
      ISSUE_STATUSES.includes(v) ? issueStatus({ status: v }, viewer === 'admin').label : v,
  }
  const offered = keys.filter(
    (key) => facets?.[key] !== undefined || (selection[key]?.length ?? 0) > 0,
  )
  return [status, ...offered.map((key) => facetFor(key, facets, seen))]
}
