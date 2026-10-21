import type { FacetSelection } from '../../patterns'
import type { ImprovementApi } from './api'
import { domainLabel, ITEM_VERIFICATION_LABELS, label } from './format'
import type { Domain, Item, ItemListParams, ItemPage, ItemVerification } from './types'

export const ITEM_PAGE_SIZE = 100
export const FIRST_ITEM_PAGE: string | null = null
const MAX_QUERY_LENGTH = 200
const VERIFICATIONS: readonly ItemVerification[] = ['verified', 'unverified', 'failing']

export type ItemFilters = Pick<ItemListParams, 'status' | 'domain_id' | 'verification' | 'q'>

export interface ItemFacetCounts {
  domain?: Record<string, number>
  verification?: Record<string, number>
}

const verificationLabel = (value: string): string => label(ITEM_VERIFICATION_LABELS, value)

const domainIdsNamed = (
  domains: readonly Domain[],
  countedIds: readonly string[],
  names: readonly string[],
): string[] => {
  const known = new Set([...domains.map((domain) => domain.id), ...countedIds])
  return [...known].filter((id) => names.includes(domainLabel(domains, id)))
}

const verificationsLabelled = (labels: readonly string[]): ItemVerification[] =>
  VERIFICATIONS.filter((value) => labels.includes(verificationLabel(value)))

export const itemFilters = (
  status: NonNullable<ItemListParams['status']>,
  selection: FacetSelection,
  domains: readonly Domain[],
  shown: ItemPage | undefined,
  query: string | undefined,
): ItemFilters => {
  const names = selection.domain ?? []
  const resolved = domainIdsNamed(domains, Object.keys(shown?.domain_counts ?? {}), names)
  const domainIds = resolved.length > 0 ? resolved : [...names]
  const verifications = verificationsLabelled(selection.verification ?? [])
  const term = query?.trim().slice(0, MAX_QUERY_LENGTH)
  return {
    status,
    ...(domainIds.length > 0 ? { domain_id: domainIds } : {}),
    ...(verifications.length > 0 ? { verification: verifications } : {}),
    ...(term ? { q: term } : {}),
  }
}

export const fetchItemsPage = (
  client: ImprovementApi,
  filters: ItemFilters,
  cursor: string | null,
): Promise<ItemPage> =>
  client.itemPage({ ...filters, limit: ITEM_PAGE_SIZE, ...(cursor ? { cursor } : {}) })

export const mergeItemPages = (pages: readonly ItemPage[]): Item[] => {
  const byId = new Map<string, Item>()
  for (const page of pages)
    for (const item of page.items) if (!byId.has(item.id)) byId.set(item.id, item)
  return [...byId.values()]
}

const countsByLabel = (
  counts: Readonly<Record<string, number>> | undefined,
  toLabel: (key: string) => string,
): Record<string, number> | undefined => {
  if (!counts) return undefined
  const out: Record<string, number> = {}
  for (const [key, count] of Object.entries(counts)) {
    const shown = toLabel(key)
    out[shown] = (out[shown] ?? 0) + count
  }
  return out
}

export const itemFacetCounts = (
  page: ItemPage | undefined,
  domains: readonly Domain[],
): ItemFacetCounts => ({
  domain: countsByLabel(page?.domain_counts, (id) => domainLabel(domains, id)),
  verification: countsByLabel(page?.verification_counts, verificationLabel),
})
