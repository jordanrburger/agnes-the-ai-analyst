import { defaultStringifySearch } from '@tanstack/react-router'
import { applyFacets, type Facet } from '../../patterns/facets'
import type { ImprovementApi } from './api'
import { listSearch, type ListSearch } from './listState'
import { IMPROVEMENT_PATH, proposalPath, type ReviewRoles } from './paths'
import { PROPOSAL_VIEWS, type ProposalView } from './proposal-columns'
import { fetchProposalsPage, firstCursors, type KindCursors } from './proposalList'
import type { ProposalSummary } from './types'

export type ReviewSearch = { view?: ProposalView } & ListSearch

const viewSearch = (raw: Record<string, unknown>): { view?: ProposalView } => {
  const view = PROPOSAL_VIEWS.find((v) => v.id === raw.view)?.id
  return view && view !== 'waiting' ? { view } : {}
}

export const reviewSearch = (raw: Record<string, unknown>): ReviewSearch => ({
  ...listSearch(raw),
  ...viewSearch(raw),
})

export const reviewListHref = (search: ReviewSearch): string =>
  IMPROVEMENT_PATH + defaultStringifySearch(search)

export const queuedProposalHref = (id: string, search: ReviewSearch): string =>
  proposalPath(id) + defaultStringifySearch(search)

type QueuePosition = Pick<ProposalSummary, 'id' | 'created_at'>

export const nextInQueue = (
  rows: readonly ProposalSummary[],
  current: QueuePosition,
): ProposalSummary | null =>
  rows.find(
    (row) => row.id !== current.id && (row.created_at ?? '') <= (current.created_at ?? ''),
  ) ?? null

export interface QueueFilter {
  search: ReviewSearch
  facets: Facet<ProposalSummary>[]
}

const searchPages = async (
  client: ImprovementApi,
  cursors: KindCursors,
  filter: QueueFilter,
  current: QueuePosition,
): Promise<ProposalSummary | null> => {
  const page = await fetchProposalsPage(client, 'open', cursors, filter.search.q)
  const hit = nextInQueue(applyFacets(page.rows, filter.facets, filter.search.f ?? {}), current)
  if (hit || !page.next) return hit
  return searchPages(client, page.next, filter, current)
}

export const nextWaitingProposal = (
  client: ImprovementApi,
  roles: ReviewRoles,
  filter: QueueFilter,
  current: QueuePosition,
): Promise<ProposalSummary | null> =>
  searchPages(client, firstCursors(roles), filter, current).catch(() => null)
