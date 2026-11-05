import { defaultStringifySearch } from '@tanstack/react-router'
import { applyFacets, type Facet } from '../../patterns/facets'
import type { ImprovementApi } from './api'
import type { ListSearch } from '../../patterns/listState'
import { IMPROVEMENT_PATH, proposalPath, type ReviewRoles } from './paths'
import { PROPOSAL_VIEWS, type ProposalView } from './proposal-columns'
import { fetchKind, type Kind, queueOrder, type QueuePosition, reviewKinds } from './proposalList'
import type { ProposalSummary } from './types'

export interface ReviewDisplaySearch {
  order?: 'newest'
  group?: 'none'
}

export type ReviewSearch = { view?: ProposalView } & ReviewDisplaySearch & ListSearch

export const viewSearch = (
  raw: Record<string, unknown>,
): { view?: ProposalView } & ReviewDisplaySearch => {
  const view = PROPOSAL_VIEWS.find((v) => v.id === raw.view)?.id
  return {
    ...(view && view !== 'waiting' ? { view } : {}),
    ...(raw.order === 'newest' ? { order: 'newest' } : {}),
    ...(raw.group === 'none' ? { group: 'none' } : {}),
  }
}

export const reviewListHref = (search: ReviewSearch): string =>
  IMPROVEMENT_PATH + defaultStringifySearch(search)

export const queuedProposalHref = (id: string, search: ReviewSearch): string =>
  proposalPath(id) + defaultStringifySearch(search)

export interface QueueFilter {
  search: ReviewSearch
  facets: Facet<ProposalSummary>[]
}

const nextOfKind = async (
  client: ImprovementApi,
  kind: Kind,
  cursor: string | null,
  filter: QueueFilter,
  current: QueuePosition,
): Promise<ProposalSummary | null> => {
  const page = await fetchKind(client, kind, 'open', cursor, filter.search.q)
  const matching = applyFacets(page.rows, filter.facets, filter.search.f ?? {})
  const hit = matching.find((row) => queueOrder(row, current) > 0) ?? null
  if (hit || !page.next) return hit
  return nextOfKind(client, kind, page.next, filter, current)
}

export const nextWaitingProposal = async (
  client: ImprovementApi,
  roles: ReviewRoles,
  filter: QueueFilter,
  current: QueuePosition,
): Promise<ProposalSummary | null> => {
  const candidates = await Promise.all(
    reviewKinds(roles).map((kind) => nextOfKind(client, kind, null, filter, current)),
  )
  return (
    candidates.filter((row): row is ProposalSummary => row !== null).sort(queueOrder)[0] ?? null
  )
}
