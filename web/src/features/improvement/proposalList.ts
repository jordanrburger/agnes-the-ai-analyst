import type { ImprovementApi } from './api'
import { WAITING_STATUSES } from './format'
import type { ReviewRoles } from './paths'
import type { ProposalListParams, ProposalSummary } from './types'

export const PROPOSAL_PAGE_SIZE = 100
const MAX_QUERY_LENGTH = 200

type Kind = 'memory' | 'semantic_model' | 'skill'
const KINDS: readonly Kind[] = ['memory', 'semantic_model', 'skill']
type Status = NonNullable<ProposalListParams['status']>
export type KindCursors = Partial<Record<Kind, string | null>>
export type StatusCounts = Record<string, number>

export interface ProposalsPage {
  rows: ProposalSummary[]
  counts: StatusCounts
  next: KindCursors | null
}

export function firstCursors(roles: ReviewRoles): KindCursors {
  return {
    ...(roles.curator ? { memory: null } : {}),
    ...(roles.isAdmin || roles.metricOwner ? { semantic_model: null } : {}),
    ...(roles.isAdmin && roles.skillProposals ? { skill: null } : {}),
  }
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

function newestFirst(a: ProposalSummary, b: ProposalSummary): number {
  return (b.created_at ?? '').localeCompare(a.created_at ?? '')
}

async function fetchKind(
  client: ImprovementApi,
  kind: Kind,
  status: Status,
  cursor: string | null,
  query: string | undefined,
) {
  const page = await client.proposalPage({
    target_kind: kind,
    status,
    limit: PROPOSAL_PAGE_SIZE,
    ...(cursor ? { cursor } : {}),
    ...(query ? { q: query.slice(0, MAX_QUERY_LENGTH) } : {}),
  })
  return {
    kind,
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
    rows: pages.flatMap((page) => page.rows).sort(newestFirst),
    counts: sumCounts(pages.map((page) => page.counts)),
    next: Object.keys(next).length > 0 ? next : null,
  }
}

export function mergePages(pages: readonly ProposalsPage[] | undefined): ProposalSummary[] {
  const byId = new Map<string, ProposalSummary>()
  for (const page of pages ?? []) for (const row of page.rows) byId.set(row.id, row)
  return [...byId.values()]
}
