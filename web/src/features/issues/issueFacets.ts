import { ORDER_LABELS, type Facet, type FacetSelection, type IndexOrdering } from '../../patterns'
import type {
  IssueCreatedWindow,
  IssueQueueFacets,
  IssueQueueFilters,
  IssueQueueOrder,
} from './api'
import type { IssueQueueRow, IssueQueueStatus } from './types'

export type IssueFilterKey = 'team' | 'category' | 'reporter' | 'parked' | 'created'

export type IssueStatusParam = 'resolved' | 'all'

export const ISSUE_ORDERINGS: readonly IndexOrdering<IssueQueueRow>[] = [
  { id: 'activity', label: ORDER_LABELS.activity },
  { id: 'created', label: ORDER_LABELS.created },
]

const STATUS_LABELS: Readonly<Record<string, string>> = { active: 'Open', resolved: 'Resolved' }

const STATUS_VALUES = ['active', 'resolved']

const CREATED_LABELS: Readonly<Record<IssueCreatedWindow, string>> = {
  '7d': 'Last 7 days',
  '30d': 'Last 30 days',
  '90d': 'Last 90 days',
  '365d': 'Last 12 months',
}

const CREATED_WINDOWS = Object.keys(CREATED_LABELS) as IssueCreatedWindow[]

const PARKED = 'parked'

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

export const queueStatus = (status: IssueStatusParam | undefined): IssueQueueStatus =>
  status ?? 'active'

export const statusSelection = (status: IssueStatusParam | undefined): string[] =>
  status === 'all' ? [] : [queueStatus(status)]

export function statusParam(values: readonly string[] | undefined): IssueStatusParam | undefined {
  const picked = values?.[0]
  if (picked === undefined) return 'all'
  return picked === 'resolved' ? 'resolved' : undefined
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
  status: IssueStatusParam | undefined,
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
  if (status === 'all') return false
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
    return {
      ...base,
      options: [PARKED],
      toggle: true,
      description: 'The send to the support tracker failed.',
    }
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
): Facet<IssueQueueRow>[] {
  const status: Facet<IssueQueueRow> = {
    key: 'status',
    label: 'Status',
    values: (row) => [row.status === 'resolved' ? 'resolved' : 'active'],
    options: STATUS_VALUES,
    order: STATUS_VALUES,
    single: true,
    counts: countsOf(facets, 'status'),
    countsCover: true,
    display: (v) => STATUS_LABELS[v] ?? v,
  }
  const offered = keys.filter(
    (key) => facets?.[key] !== undefined || (selection[key]?.length ?? 0) > 0,
  )
  return [status, ...offered.map((key) => facetFor(key, facets, seen))]
}
