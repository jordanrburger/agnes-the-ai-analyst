import type { ImprovementApi } from './api'
import { WAITING_STATUSES } from './format'
import type { FacetSelection } from '../../patterns'
import type { ReviewRoles } from './paths'
import { kindRequest, requestFilters, type CountedPage, type KindFacet } from './reviewFilters'
import type { Domain, ProposalListParams, ProposalSummary } from './types'

export const PROPOSAL_PAGE_SIZE = 100
const MAX_QUERY_LENGTH = 200

export type Kind = 'memory' | 'semantic_model' | 'skill'
const KINDS: readonly Kind[] = ['memory', 'semantic_model', 'skill']
type Status = NonNullable<ProposalListParams['status']>
export type KindCursors = Partial<Record<Kind, string | null>>
export type StatusCounts = Record<string, number>

export interface ProposalsPage {
  rows: ProposalSummary[]
  counts: StatusCounts
  next: KindCursors | null
  total?: number
  facetSources?: FacetSource[]
}

export interface FacetSource {
  kind: Kind
  page: CountedPage
  only?: KindFacet
}

const reviews = (roles: ReviewRoles, kind: Kind): boolean => {
  if (kind === 'memory') return roles.curator
  if (kind === 'skill') return roles.isAdmin && roles.skillProposals === true
  return roles.isAdmin || roles.metricOwner
}

export const reviewKinds = (roles: ReviewRoles): Kind[] =>
  KINDS.filter((kind) => reviews(roles, kind))

export function firstCursors(roles: ReviewRoles): KindCursors {
  return Object.fromEntries(reviewKinds(roles).map((kind) => [kind, null]))
}

function sumCounts(all: readonly StatusCounts[]): StatusCounts {
  const total: StatusCounts = {}
  for (const counts of all)
    for (const [status, n] of Object.entries(counts)) total[status] = (total[status] ?? 0) + n
  return total
}

export function statusTotal(counts: StatusCounts, status: Status): number {
  const statuses = status === 'open' ? WAITING_STATUSES : [status]
  return statuses.reduce((sum, name) => sum + (counts[name] ?? 0), 0)
}

export type QueuePosition = Pick<ProposalSummary, 'id' | 'created_at' | 'target_kind'>

const kindRank = (row: QueuePosition): number => KINDS.findIndex((kind) => kind === row.target_kind)

const byId = (a: string, b: string): number => (a < b ? -1 : a > b ? 1 : 0)

export const queueOrder = (a: QueuePosition, b: QueuePosition): number =>
  (b.created_at ?? '').localeCompare(a.created_at ?? '') ||
  kindRank(a) - kindRank(b) ||
  byId(a.id, b.id)

type KindFilters = Pick<ProposalListParams, 'action' | 'check' | 'domain_id'>

export async function fetchKind(
  client: ImprovementApi,
  kind: Kind,
  status: Status,
  cursor: string | null,
  query: string | undefined,
  filters: KindFilters = {},
  limit: number = PROPOSAL_PAGE_SIZE,
) {
  const page = await client.proposalPage({
    target_kind: kind,
    status,
    limit,
    ...filters,
    ...(cursor ? { cursor } : {}),
    ...(query ? { q: query.slice(0, MAX_QUERY_LENGTH) } : {}),
  })
  return {
    kind,
    page,
    rows: page.proposals,
    counts: page.status_counts ?? {},
    next: page.next_cursor ?? null,
  }
}

export async function fetchProposalsPage(
  client: ImprovementApi,
  status: Status,
  cursors: KindCursors,
  query?: string,
): Promise<ProposalsPage> {
  const pages = await Promise.all(
    KINDS.flatMap((kind) => {
      const cursor = cursors[kind]
      return cursor === undefined ? [] : [fetchKind(client, kind, status, cursor, query)]
    }),
  )
  const next: KindCursors = {}
  for (const page of pages) if (page.next !== null) next[page.kind] = page.next
  return {
    rows: pages.flatMap((page) => page.rows).sort(queueOrder),
    counts: sumCounts(pages.map((page) => page.counts)),
    next: Object.keys(next).length > 0 ? next : null,
  }
}

export function mergePages(pages: readonly ProposalsPage[] | undefined): ProposalSummary[] {
  const byId = new Map<string, ProposalSummary>()
  for (const page of pages ?? []) for (const row of page.rows) byId.set(row.id, row)
  return [...byId.values()]
}

export interface ReviewFilter {
  selection: FacetSelection
  domains: readonly Domain[]
  query?: string
}

const excludedCounts = async (
  client: ImprovementApi,
  kind: Kind,
  status: Status,
  filter: ReviewFilter,
): Promise<FacetSource | null> => {
  const plan = kindRequest(kind, filter.selection, filter.domains, status)
  const only = plan.excludedBy.length === 1 ? plan.excludedBy[0] : undefined
  if (!only) return null
  const fetched = await fetchKind(client, kind, status, null, filter.query, requestFilters(plan), 1)
  return { kind, page: fetched.page, only }
}

export async function fetchFilteredPage(
  client: ImprovementApi,
  roles: ReviewRoles,
  status: Status,
  cursors: KindCursors,
  filter: ReviewFilter,
): Promise<ProposalsPage> {
  const plans = reviewKinds(roles).map((kind) =>
    kindRequest(kind, filter.selection, filter.domains, status),
  )
  const included = plans.filter(
    (plan) => plan.excludedBy.length === 0 && cursors[plan.kind] !== undefined,
  )
  const excluded = plans.filter((plan) => plan.excludedBy.length > 0)
  const first = Object.values(cursors).every((cursor) => cursor === null)
  const [pages, others] = await Promise.all([
    Promise.all(
      included.map((plan) =>
        fetchKind(
          client,
          plan.kind,
          status,
          cursors[plan.kind] ?? null,
          filter.query,
          requestFilters(plan),
        ),
      ),
    ),
    first
      ? Promise.all(excluded.map((plan) => excludedCounts(client, plan.kind, status, filter)))
      : Promise.resolve<(FacetSource | null)[]>([]),
  ])
  const next: KindCursors = {}
  for (const page of pages) if (page.next !== null) next[page.kind] = page.next
  return {
    rows: pages.flatMap((page) => page.rows).sort(queueOrder),
    counts: sumCounts(pages.map((page) => page.counts)),
    next: Object.keys(next).length > 0 ? next : null,
    total: pages.reduce((sum, page) => sum + (page.page.total ?? 0), 0),
    facetSources: [
      ...pages.map((page): FacetSource => ({ kind: page.kind, page: page.page })),
      ...others.filter((source): source is FacetSource => source !== null),
    ],
  }
}

export async function reviewQueueSummary(
  client: ImprovementApi,
  roles: ReviewRoles,
  shown: number,
): Promise<{ total: number; rows: ProposalSummary[] }> {
  const pages = await Promise.all(
    reviewKinds(roles).map((kind) => fetchKind(client, kind, 'open', null, undefined, {}, shown)),
  )
  return {
    total: pages.reduce((sum, page) => sum + statusTotal(page.counts, 'open'), 0),
    rows: pages
      .flatMap((page) => page.rows)
      .sort(queueOrder)
      .slice(0, shown),
  }
}
